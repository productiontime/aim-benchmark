"""Reference-free & screenshot-assisted base UI / EQ / Brand audits for AIM Benchmark 0.11.0.

Subcommands & Gate Kinds:
  - ui-resize          (audit_ui_resize): catches non-uniform AffineTransform::scale(sx, sy),
                       missing aspect lock on scaled editors, bitmap panel stretching, and
                       aspect drift across multi-size captures.
  - ui-popups          (audit_ui_popups): catches PopupMenu anchored to container (`this`) on
                       multi-control bars/drawers, missing LookAndFeel/parentComponent (causing
                       stock JUCE blue-grey menu fallback), light-on-dark theme clashes, and
                       stock JUCE LookAndFeel_V4 slate-teal popup blocks in screenshots.
  - eq-filter-behavior (audit_eq_filter_behavior): catches Low Cut (High Pass) / High Cut
                       (Low Pass) EQ & Sidechain-EQ bands locked flat at 0 dB with no vertical
                       drag -> Q/resonance bending, or DSP cut filters ignoring Q / slope.
  - ui-brand-hygiene   (audit_ui_brand_hygiene): fails on leaked third-party/reference brand
                       names in UI text/OCR, and flags unapproved non-typographic graphic icons
                       or binary/grid marks with `NEEDS_APPROVAL [ask Dane]` unless signed off.
"""
import argparse
import glob
import json
import math
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AIM_VER_DIR = os.path.dirname(HERE)
IMGTOOL = os.path.join(AIM_VER_DIR, "bin", "ImgTool")

CPP_EXTS = (".h", ".hpp", ".cpp", ".cc", ".mm", ".inc")

DEFAULT_FORBIDDEN_BRANDS = [
    "cenozoix",
    "three-body",
    "three body tech",
    "threebody",
    "fabfilter",
    "pro-c",
    "pro-q",
    "pro-l",
    "pro-mb",
    "pro-r",
    "linmb",
    "ml4000",
    "mcdsp",
    "waves audio",
    "universal audio",
    "shadow hills",
    "empirical labs",
    "izotope",
    "ozone",
    "sonnox",
    "brainworx",
    "plugin alliance",
    "slate digital",
    "valhalla",
    "soundtoys",
    "softube",
    "acustica",
    "oeksound",
    "soothe2",
    "gullfoss",
    "smart:comp",
    "sonible",
    "solid state logic",
    "ssl 4000",
    "neve 33609",
    "api 2500",
    "tube-tech",
    "teletronix",
    "fairchild 670",
    "pultec",
]

CONTAINER_CLASS_RX = re.compile(
    r"(bar|header|footer|drawer|panel|page|section|bridge|controls|popover|editor|view|frame|rack)",
    re.I,
)


def _strip_comments(text):
    """Strip C/C++ comments while preserving exact line count/numbers."""
    out = []
    i = 0
    n = len(text)
    in_str = False
    in_chr = False
    in_line = False
    in_blk = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line:
            if ch == "\n":
                in_line = False
                out.append("\n")
            i += 1
            continue
        if in_blk:
            if ch == "*" and nxt == "/":
                in_blk = False
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
            continue
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if in_chr:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == "'":
                in_chr = False
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_blk = True
            i += 2
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "'":
            in_chr = True
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _walk_cpp(source_dir):
    if not source_dir or not os.path.isdir(source_dir):
        return []
    out = []
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if d not in ("JUCE", "_deps", "build", ".git", "node_modules")]
        for fn in sorted(files):
            if fn.endswith(CPP_EXTS):
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, source_dir)
                try:
                    raw = open(p, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                stripped = _strip_comments(raw)
                out.append((rel, p, raw.splitlines(), stripped.splitlines(), stripped))
    return out


def _apply_accepted(issues, accepted):
    acc = [re.compile(x["match"]) if isinstance(x, dict) else re.compile(str(x)) for x in (accepted or [])]
    kept = []
    suppressed = []
    for iss in issues:
        if any(rx.search(iss["msg"]) for rx in acc):
            suppressed.append(iss)
        else:
            kept.append(iss)
    return kept, suppressed


def _ocr_picture(png_path):
    cache = png_path + ".ocr.json"
    if not os.path.exists(cache) and os.path.exists(IMGTOOL):
        subprocess.run([IMGTOOL, "ocr", png_path, cache], capture_output=True)
    if os.path.exists(cache):
        try:
            return json.load(open(cache))
        except Exception:
            pass
    return {"texts": []}


def _expand_pictures(pictures):
    if not pictures:
        return []
    if isinstance(pictures, str):
        pictures = [pictures]
    out = []
    for pat in pictures:
        if any(c in pat for c in "*?[]"):
            out.extend(sorted(glob.glob(pat)))
        elif os.path.isdir(pat):
            out.extend(sorted(glob.glob(os.path.join(pat, "*.png")) + glob.glob(os.path.join(pat, "*.jpg"))))
        elif os.path.exists(pat):
            out.append(pat)
    return out


# ------------------------------------------------------------------ 1. UI-RESIZE
def audit_ui_resize(out_dir, source_dir=None, pictures=None, accepted=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    scale_rx = re.compile(r"AffineTransform\s*::\s*scale\s*\(\s*([^,\)\n]+?)\s*,\s*([^,\)\n]+?)\s*\)")
    for rel, _, _, code_lines, stripped in files:
        for ln, line in enumerate(code_lines, 1):
            for m in scale_rx.finditer(line):
                sx, sy = m.group(1).strip(), m.group(2).strip()
                if sx != sy:
                    # Catch canvas / component setTransform scaling or resized() non-uniform transforms
                    in_set_tx = "setTransform" in line or (ln > 1 and "setTransform" in code_lines[ln - 2])
                    looks_component_scale = in_set_tx or bool(re.search(r"\b(sx|sy|scaleX|scaleY|width|height)\b", sx + "," + sy))
                    if looks_component_scale:
                        issues.append({
                            "kind": "non-uniform-scale",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Non-uniform AffineTransform::scale({sx}, {sy}) stretches the UI like a bitmap "
                                "(turns circular knobs into ovals and distorts text). Use uniform scale `s = jmin(sx, sy)` with "
                                "an aspect-locked constrainer (`setFixedAspectRatio`) or native vector re-layout in `resized()`."
                            ),
                        })

        has_resizable = bool(re.search(r"\bsetResizable\s*\(\s*true\b", stripped))
        has_transform_scale = bool(re.search(r"setTransform\s*\([^;\n]*AffineTransform\s*::\s*scale", stripped))
        has_aspect_lock = bool(re.search(r"(setFixedAspectRatio|getConstrainer|BoundsConstrainer)", stripped))
        if has_resizable and has_transform_scale and not has_aspect_lock:
            issues.append({
                "kind": "unconstrained-resize-transform",
                "severity": "error",
                "file": rel,
                "line": 1,
                "msg": (
                    f"{rel}: Editor enables `setResizable(true)` and scales the canvas via `setTransform(...)` without "
                    "`setFixedAspectRatio(...)` / BoundsConstrainer, allowing non-proportional stretching."
                ),
            })

        for ln, line in enumerate(code_lines, 1):
            if "stretchToFit" in line and ("drawImage" in line or "RectanglePlacement" in line):
                issues.append({
                    "kind": "bitmap-stretch",
                    "severity": "warn",
                    "file": rel,
                    "line": ln,
                    "msg": f"{rel}:{ln}: `RectanglePlacement::stretchToFit` stretches bitmap artwork non-proportionally.",
                })

    # Project-wide editor small-screen clamp & corner resizer + 50% min-size check
    # Ignore standalone research/comparison tools (StudyEditor, OriginalPluginForComparison)
    prod_editors = [
        (rel, stripped) for rel, _, _, _, stripped in files
        if re.search(r"\bsetResizable\s*\(", stripped)
        and not rel.startswith("03-sections/")
        and not re.search(r"(StudyEditor|OriginalPluginForComparison|PluginEditor\.cpp\.bak)", rel)
    ]
    if prod_editors:
        all_prod_editor_txt = "\n".join(s for _, s in prod_editors)
        # 1) Corner resizer: look for explicit `setResizable(true, false)` with no custom corner handle
        for rel, stripped in prod_editors:
            m_res = re.search(r"\bsetResizable\s*\(\s*true\s*,\s*([^)\n]+)\)", stripped)
            if m_res and m_res.group(1).strip() == "false" and "ResizableCornerComponent" not in stripped:
                issues.append({
                    "kind": "missing-corner-resizer",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": (
                        f"{rel}: Editor calls `setResizable(true, false)` with no bottom-right corner resize grip. "
                        "Use `setResizable(true, true)` so users can drag the bottom-right corner freely."
                    ),
                })
        # 2) Small-screen startup clamp (`userArea`): must open compact and never exceed smaller laptop screens
        if not re.search(r"(getPrimaryDisplay|getDisplays)[\s\S]{0,120}userArea", all_prod_editor_txt):
            first_rel = prod_editors[0][0]
            issues.append({
                "kind": "missing-small-screen-clamp",
                "severity": "error",
                "file": first_rel,
                "line": 1,
                "msg": (
                    f"{first_rel}: Editor opens at a hardcoded initial size without clamping against the display's "
                    "`userArea` (`Desktop::getInstance().getDisplays().getPrimaryDisplay()->userArea`). "
                    "MBS standard: start compact (e.g. `min(compactW, userArea * 0.60)`, scaleable down to `50%`) so smaller screens can always resize/close cleanly."
                ),
            })
        # 3) Check minimum resize limit allows scaling down toward 50% (flag if minW / baseW > 0.60)
        for rel, stripped in prod_editors:
            m_lim = re.search(r"setResizeLimits\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,", stripped)
            if m_lim:
                min_w, max_w = int(m_lim.group(1)), int(m_lim.group(3))
                # Look up 100% design width in this editor's own file or Layout/Palette constants referenced nearby
                m_des = re.search(r"(?:kDesignW|baseW)\s*(?:=\s*|\{\s*)(\d+)", stripped)
                if not m_des and "kDesignW" in stripped:
                    m_des = re.search(r"kDesignW\s*(?:=\s*|\{\s*)(\d+)", "\n".join(s for _, _, _, _, s in files))
                base_w = float(m_des.group(1)) if m_des else (max_w / 2.0 if max_w >= 2000 else 1000.0)
                if base_w > 0 and (min_w / base_w) > 0.60 and (max_w <= 0 or min_w / max_w > 0.50):
                    issues.append({
                        "kind": "min-size-above-50pct",
                        "severity": "error",
                        "file": rel,
                        "line": 1,
                        "msg": (
                            f"{rel}: Minimum resize width `{min_w} px` is {min_w * 100 / base_w:.0f}% of design width ({int(base_w)} px) — "
                            f"must allow shrinking down to `50%` (`{int(base_w * 0.5)} px`)."
                        ),
                    })

    pics = _expand_pictures(pictures)
    resize_pics = [
        p for p in pics
        if re.search(r"(resize|aspect|100%|125%|150%|_1x|_2x|full)", os.path.basename(p), re.I)
    ]
    if len(resize_pics) >= 2:
        from PIL import Image
        import numpy as np
        dims = []
        for p in resize_pics:
            try:
                im = Image.open(p).convert("L")
                w, h = im.size
                arr = np.asarray(im, dtype=np.float32)
                gx = np.abs(np.diff(arr, axis=1)).mean()
                gy = np.abs(np.diff(arr, axis=0)).mean()
                dims.append((p, w, h, w / max(1, h), float(gx + gy)))
            except Exception:
                continue
        if len(dims) >= 2:
            base_ar = dims[0][3]
            base_w = dims[0][1]
            base_edge = max(1e-6, dims[0][4])
            for p, w, h, ar, edge in dims[1:]:
                drift = abs(ar - base_ar) / max(1e-6, base_ar)
                if drift > 0.025 and (w != dims[0][1] or h != dims[0][2]):
                    issues.append({
                        "kind": "aspect-drift",
                        "severity": "error",
                        "file": os.path.basename(p),
                        "line": 0,
                        "msg": (
                            f"{os.path.basename(p)} ({w}x{h}): aspect ratio {ar:.3f} drifts {drift * 100:.1f}% from "
                            f"{os.path.basename(dims[0][0])} ({base_ar:.3f}) — stretched UI resize."
                        ),
                    })
                if w > base_w * 1.15 and edge < base_edge * 0.55:
                    issues.append({
                        "kind": "blurry-upscale",
                        "severity": "warn",
                        "file": os.path.basename(p),
                        "line": 0,
                        "msg": f"{os.path.basename(p)} ({w}x{h}): upscaled UI edge sharpness dropped {(1 - edge / base_edge) * 100:.0f}%.",
                    })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    res = {
        "check": "ui-resize",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-resize.json"), "w"), indent=2)
    lines = [
        f"# UI Resize Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} C++ files, {len(pics)} pictures. {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: no non-uniform transform scaling or unconstrained resize stretching found.")
    open(os.path.join(out_dir, "UI-RESIZE.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 2. UI-POPUPS
def _luma_hex(hex_str):
    s = hex_str.lower().replace("0x", "")
    if len(s) == 8:
        r, g, b = int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16)
    elif len(s) == 6:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    else:
        return None
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _detect_stock_juce_popup_in_png(png_path):
    """Detect stock JUCE LookAndFeel_V4 cool slate-teal menu blocks (#263238..#37474f) on neutral/warm UI."""
    try:
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.int16)
    except Exception:
        return None
    if im.shape[0] < 60 or im.shape[1] < 80:
        return None
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    med_r, med_g, med_b = np.median(r), np.median(g), np.median(b)
    if abs(int(med_b) - int(med_r)) >= 10:
        return None  # chassis itself is deliberately cool blue/teal

    slate = (r >= 26) & (r <= 68) & (g >= 40) & (g <= 80) & (b >= 48) & (b <= 90) & ((b - r) >= 10) & (b >= g)
    total = int(slate.sum())
    if total < 2200:
        return None

    row_hits = slate.sum(axis=1) >= 40
    col_hits = slate.sum(axis=0) >= 35
    if row_hits.sum() >= 35 and col_hits.sum() >= 45:
        ys = np.where(row_hits)[0]
        xs = np.where(col_hits)[0]
        box_h = int(ys[-1] - ys[0] + 1)
        box_w = int(xs[-1] - xs[0] + 1)
        sub = slate[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
        if sub.mean() >= 0.35 and box_w >= 45 and box_h >= 35:
            if box_w >= int(im.shape[1] * 0.92) and box_h >= int(im.shape[0] * 0.92):
                return None  # outer plugin chassis, not an overlaid popup menu
            med_pop = np.median(im[slate], axis=0)
            return {
                "box": [int(xs[0]), int(ys[0]), box_w, box_h],
                "pixels": total,
                "popup_rgb": [int(med_pop[0]), int(med_pop[1]), int(med_pop[2])],
                "canvas_rgb": [int(med_r), int(med_g), int(med_b)],
            }
    return None


def _detect_stock_juce_dialog_in_png(png_path):
    """Detect unthemed stock JUCE DialogWindow / DocumentWindow titlebars and red close buttons.

    Unlike `_detect_stock_juce_popup_in_png`, this does NOT bail out on cool blue-slate plugin
    chassis (which caused *Stream from apps* to slip through on blue-grey plugins).
    """
    try:
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.int16)
    except Exception:
        return None
    H, W, _ = im.shape
    if H < 100 or W < 160:
        return None
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]

    # Stock JUCE V4 DialogWindow titlebar strip: cool slate-teal (#263238..#3d4c55)
    slate = (r >= 26) & (r <= 68) & (g >= 38) & (g <= 80) & (b >= 45) & (b <= 92) & ((b - r) >= 8) & (b >= g)
    # Stock JUCE red close button (#8d2323..#d03030)
    red_btn = (r >= 115) & (g <= 80) & (b <= 80) & ((r - g) >= 55) & ((r - b) >= 55)

    min_bar_w = max(160, int(W * 0.18))
    bar_rows = slate.sum(axis=1) >= min_bar_w
    if bar_rows.sum() >= 18:
        ys = np.where(bar_rows)[0]
        # Find longest contiguous vertical band of titlebar rows (height 18..90 px)
        bands = []
        s0 = int(ys[0])
        prev = s0
        for y in ys[1:]:
            yi = int(y)
            if yi > prev + 3:
                bands.append((s0, prev))
                s0 = yi
            prev = yi
        bands.append((s0, prev))
        for y0, y1 in bands:
            bh = y1 - y0 + 1
            if not (18 <= bh <= 96):
                continue
            band_slate = slate[y0:y1 + 1, :]
            band_cols = band_slate.sum(axis=0) >= max(10, int(bh * 0.55))
            if band_cols.sum() < min_bar_w:
                continue
            xs = np.where(band_cols)[0]
            bx0, bx1 = int(xs[0]), int(xs[-1])
            # Check for stock JUCE red close button directly inside or adjacent to this titlebar band
            pad_x0 = max(0, bx0 - max(90, int(bh * 2.2)))
            pad_x1 = min(W, bx1 + max(90, int(bh * 2.2)))
            r_band = red_btn[y0:y1 + 1, pad_x0:pad_x1]
            r_px = int(r_band.sum())
            if r_px >= max(120, int(bh * bh * 0.14)):
                rys, rxs = np.where(r_band)
                rw = int(rxs.max() - rxs.min() + 1)
                rh = int(rys.max() - rys.min() + 1)
                # Close button is compact & roughly square (not a wide red EQ/meter bar)
                if 14 <= rw <= bh * 2.4 and 14 <= rh <= bh + 4:
                    tb_rgb = np.median(im[y0:y1 + 1, bx0:bx1 + 1][band_slate[:, bx0:bx1 + 1]], axis=0)
                    # Sample interior just below titlebar
                    int_y0 = min(H - 1, y1 + 8)
                    int_y1 = min(H, y1 + max(40, int(bh * 3.0)))
                    int_rgb = np.median(im[int_y0:int_y1, bx0:bx1 + 1].reshape(-1, 3), axis=0)
                    return {
                        "kind": "stock-juce-dialog-screenshot",
                        "box": [bx0, y0, bx1 - bx0 + 1, bh],
                        "titlebar_rgb": [int(tb_rgb[0]), int(tb_rgb[1]), int(tb_rgb[2])],
                        "interior_rgb": [int(int_rgb[0]), int(int_rgb[1]), int(int_rgb[2])],
                        "close_btn_px": r_px,
                    }

    # Pass 2: red-close-button-anchored pass (handles solid blue-slate plugin chassis surrounding a dark modal)
    r_rows = np.where(red_btn.sum(axis=1) >= 8)[0]
    if len(r_rows) >= 14:
        rbands = []
        s0 = int(r_rows[0])
        prev = s0
        for ry in r_rows[1:]:
            ryi = int(ry)
            if ryi > prev + 3:
                rbands.append((s0, prev))
                s0 = ryi
            prev = ryi
        rbands.append((s0, prev))
        for ry0, ry1 in rbands:
            rh = ry1 - ry0 + 1
            if not (14 <= rh <= 75):
                continue
            r_cols = np.where(red_btn[ry0:ry1 + 1, :].sum(axis=0) >= max(4, int(rh * 0.3)))[0]
            if len(r_cols) < 14:
                continue
            cbands = []
            c0 = int(r_cols[0])
            cprev = c0
            for rx in r_cols[1:]:
                rxi = int(rx)
                if rxi > cprev + 3:
                    cbands.append((c0, cprev))
                    c0 = rxi
                cprev = rxi
            cbands.append((c0, cprev))
            for rx0, rx1 in cbands:
                rw = rx1 - rx0 + 1
                if not (14 <= rw <= 75):
                    continue
                ratio = rw / float(rh)
                if not (0.5 <= ratio <= 2.2):
                    continue
                patch = red_btn[ry0:ry1 + 1, rx0:rx1 + 1]
                r_px = int(patch.sum())
                if float(r_px) / float(rw * rh) < 0.25:
                    continue
                for sx0, sx1 in ((rx1 + 2, min(W, rx1 + 420)), (max(0, rx0 - 420), max(0, rx0 - 2))):
                    if (sx1 - sx0) < 140:
                        continue
                    strip = slate[ry0:ry1 + 1, sx0:sx1]
                    if strip.size == 0 or float(strip.mean()) < 0.55:
                        continue
                    int_y0 = min(H - 1, ry1 + 8)
                    int_y1 = min(H, ry1 + 48)
                    if int_y1 <= int_y0:
                        continue
                    tb_rgb = np.median(im[ry0:ry1 + 1, sx0:sx1][strip], axis=0)
                    int_rgb = np.median(im[int_y0:int_y1, sx0:sx1].reshape(-1, 3), axis=0)
                    if float(np.sum(np.abs(tb_rgb - int_rgb))) >= 24.0:
                        bx0 = min(rx0, sx0)
                        bx1 = max(rx1, sx1)
                        return {
                            "kind": "stock-juce-dialog-screenshot",
                            "box": [bx0, ry0, bx1 - bx0 + 1, rh],
                            "titlebar_rgb": [int(tb_rgb[0]), int(tb_rgb[1]), int(tb_rgb[2])],
                            "interior_rgb": [int(int_rgb[0]), int(int_rgb[1]), int(int_rgb[2])],
                            "close_btn_px": r_px,
                        }

    # Secondary check: stark flat dark/light modal rectangle clashing with a noticeably different chassis
    med_all = np.median(im.reshape(-1, 3), axis=0)
    luma_all = (0.2126 * med_all[0] + 0.7152 * med_all[1] + 0.0722 * med_all[2]) / 255.0
    # Scan top 20% for a bright flat titlebar (>0.72 luma) over a dark chassis (<0.28 luma), or vice versa
    if luma_all < 0.28:
        row_luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        bright_rows = (row_luma > 0.72).sum(axis=1) >= int(W * 0.30)
        if bright_rows.sum() >= 20:
            ys = np.where(bright_rows)[0]
            if int(ys[-1] - ys[0] + 1) <= 72:
                return {
                    "kind": "dialog-theme-clash-screenshot",
                    "box": [0, int(ys[0]), W, int(ys[-1] - ys[0] + 1)],
                    "titlebar_rgb": [int(np.median(r[ys])), int(np.median(g[ys])), int(np.median(b[ys]))],
                    "interior_rgb": [int(med_all[0]), int(med_all[1]), int(med_all[2])],
                    "close_btn_px": 0,
                }
    return None


def audit_ui_popups(out_dir, source_dir=None, pictures=None, accepted=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    has_custom_popup_lnf = any(
        re.search(r"drawPopupMenuBackground|PopupMenu\s*::\s*backgroundColourId", stripped)
        for _, _, _, _, stripped in files
    )
    has_global_default_lnf = any(
        "setDefaultLookAndFeel" in stripped for _, _, _, _, stripped in files
    )
    has_editor_lnf = any(
        re.search(r"\bsetLookAndFeel\s*\(\s*&", stripped) for _, _, _, _, stripped in files
    )

    chassis_lumas = []
    popup_bg_defs = []

    for rel, _, _, code_lines, _ in files:
        in_popup_bg_fn = False
        for ln, line in enumerate(code_lines, 1):
            if "drawPopupMenuBackground" in line:
                in_popup_bg_fn = True
            elif in_popup_bg_fn and line.strip().startswith("}"):
                in_popup_bg_fn = False
            if re.search(r"PopupMenu\s*::\s*backgroundColourId", line) or (in_popup_bg_fn and "fill" in line):
                hm = re.search(r"0x[0-9a-fA-F]{6,8}", line)
                if hm:
                    lu = _luma_hex(hm.group(0))
                    if lu is not None:
                        popup_bg_defs.append((rel, ln, hm.group(0), lu))
            elif re.search(r"(chassis|canvasBg|displayBg|panelBg|panelDark|headerTop|headerBottom|background|bgDark|bgTop|bgBottom)", line, re.I) and "PopupMenu" not in line and "highlight" not in line.lower():
                hm = re.search(r"0x[0-9a-fA-F]{6,8}", line)
                if hm:
                    lu = _luma_hex(hm.group(0))
                    if lu is not None:
                        chassis_lumas.append(lu)

        # Check PopupMenu::showMenuAsync / showAt calls
        enclosing_class = ""
        for ln, line in enumerate(code_lines, 1):
            cm = re.search(r"\b(?:class|struct)\s+([A-Za-z_][A-Za-z0-9_]*)", line)
            if cm:
                enclosing_class = cm.group(1)

            if not re.search(r"\bshowMenuAsync\s*\(|\bshowAt\s*\(", line):
                continue

            # Gather statement options context (-12 to +6 lines)
            lo = max(0, ln - 13)
            hi = min(len(code_lines), ln + 6)
            ctx_pre = "\n".join(code_lines[lo:ln])
            ctx_stmt = "\n".join(code_lines[max(0, ln - 2):hi])

            # Extract PopupMenu variable name if `var.showMenuAsync(`
            vm = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*\.\s*(?:showMenuAsync|showAt)\s*\(", line)
            mvar = vm.group(1) if vm else None

            # 1) Anchored to full container (`this`) instead of button/node rect
            if re.search(r"withTargetComponent\s*\(\s*this\s*\)", ctx_stmt) and "withTargetScreenArea" not in ctx_stmt:
                who = enclosing_class if enclosing_class else os.path.basename(rel)
                if CONTAINER_CLASS_RX.search(who):
                    issues.append({
                        "kind": "container-anchored-popup",
                        "severity": "error",
                        "file": rel,
                        "line": ln,
                        "msg": (
                            f"{rel}:{ln}: PopupMenu uses `.withTargetComponent(this)` inside container `{who}` "
                            "instead of `.withTargetScreenArea(localAreaToGlobal(controlRect))` — popup menus open at the container edge "
                            "instead of next to the clicked button or EQ node."
                        ),
                    })

            # 2) Bare PopupMenu::Options() with no target/parent/LookAndFeel -> stock JUCE default popup
            has_parent = "withParentComponent" in ctx_stmt
            has_target = "withTargetComponent" in ctx_stmt or "withTargetScreenArea" in ctx_stmt
            has_var_lnf = bool(mvar and re.search(rf"\b{re.escape(mvar)}\s*\.\s*setLookAndFeel\b", ctx_pre))
            has_any_lnf_opt = "setLookAndFeel" in ctx_pre and "nullptr" not in ctx_pre
            no_lnf_attached = not (has_global_default_lnf or has_editor_lnf or has_var_lnf or has_any_lnf_opt)
            if (not has_custom_popup_lnf) or no_lnf_attached or (not has_parent and not has_target):
                issues.append({
                    "kind": "unthemed-juce-popup",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: PopupMenu opened without a custom PopupMenu LookAndFeel / `.withParentComponent(...)` — "
                        "JUCE renders stock default `LookAndFeel_V4` blue-grey styling instead of matching the plugin theme."
                    ),
                })

    if chassis_lumas and popup_bg_defs:
        chassis_lumas.sort()
        med_chassis = chassis_lumas[len(chassis_lumas) // 2]
        for rel, ln, hx, lu in popup_bg_defs:
            if (med_chassis < 0.25 and lu > 0.70) or (med_chassis > 0.70 and lu < 0.25):
                issues.append({
                    "kind": "popup-theme-clash",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: PopupMenu background {hx} (luma {lu:.2f}) clashes starkly with chassis background "
                        f"(median luma {med_chassis:.2f}). Match popup surface colors to the plugin's chassis palette."
                    ),
                })

    # Also audit DialogWindow / DocumentWindow / AlertWindow / CallOutBox theming
    dlg_ctor_rx = re.compile(
        r"\b(?:DialogWindow\s*::\s*LaunchOptions|DialogWindow|DocumentWindow|AlertWindow|CallOutBox)\b"
    )
    dlg_show_rx = re.compile(
        r"\b(?:launchAsync|showDialog|showOkCancelBox|showYesNoCancelBox|showMessageBoxAsync|DialogWindow\s*\(|new\s+(?:juce::)?DialogWindow)\b"
    )
    for rel, _, _, code_lines, stripped in files:
        if not dlg_ctor_rx.search(stripped):
            continue
        for ln, line in enumerate(code_lines, 1):
            # Ignore simple class declarations / comments / forward declarations
            if re.search(r"^\s*(?:class|struct)\s+", line) or line.strip().endswith(";"):
                if "LaunchOptions" not in line and "show" not in line and "launchAsync" not in line and "useNativeTitleBar" not in line and "setUsingNativeTitleBar" not in line:
                    continue
            # 1) Explicit native titlebar on custom-skinned dialog window
            if re.search(r"(?:setUsingNativeTitleBar\s*\(\s*true\s*\)|useNativeTitleBar\s*=\s*true)", line):
                issues.append({
                    "kind": "stock-juce-titlebar",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: Dialog/Document window enables OS/native titlebar (`useNativeTitleBar = true` / "
                        "`setUsingNativeTitleBar(true)`) instead of matching the plugin chassis theme."
                    ),
                })
                continue
            # 2) DialogWindow / AlertWindow / CallOutBox launch without LookAndFeel or themed background
            if dlg_ctor_rx.search(line) and dlg_show_rx.search(line):
                lo = max(0, ln - 14)
                hi = min(len(code_lines), ln + 16)
                ctx = "\n".join(code_lines[lo:hi])
                has_dlg_lnf = bool(
                    has_global_default_lnf
                    or has_editor_lnf
                    or re.search(r"setLookAndFeel|lookAndFeel|useNativeTitleBar\s*=\s*false|setUsingNativeTitleBar\s*\(\s*false\s*\)", ctx)
                )
                has_dlg_bg = bool(
                    re.search(r"dialogBackgroundColour|backgroundColour|backgroundColourId|DocumentWindow::backgroundColourId|setBackgroundColour", ctx)
                )
                if (not has_dlg_lnf) or (not has_dlg_bg and "DialogWindow" in line):
                    issues.append({
                        "kind": "unthemed-dialog-window",
                        "severity": "error",
                        "file": rel,
                        "line": ln,
                        "msg": (
                            f"{rel}:{ln}: Dialog/Alert/CallOut window created without attaching custom LookAndFeel and "
                            "matching `backgroundColour` (`useNativeTitleBar = false`) — JUCE renders stock default "
                            "slate-teal chrome with red close button instead of matching the plugin theme."
                        ),
                    })
            elif re.search(r"DialogWindow\s*::\s*LaunchOptions", line):
                lo = max(0, ln - 2)
                hi = min(len(code_lines), ln + 20)
                ctx = "\n".join(code_lines[lo:hi])
                if "launchAsync" in ctx or "create" in ctx:
                    has_custom_bg = bool(re.search(r"\bbackgroundColour\b|\bsetBackgroundColour\b|dialogBackgroundColour", ctx))
                    has_no_native = bool(re.search(r"useNativeTitleBar\s*=\s*false", ctx))
                    has_lnf = bool(re.search(r"setLookAndFeel|lookAndFeel", ctx) or has_global_default_lnf)
                    if not (has_custom_bg and has_no_native and has_lnf):
                        issues.append({
                            "kind": "unthemed-dialog-window",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: `DialogWindow::LaunchOptions` missing one or more of: "
                                "`backgroundColour` (plugin chassis), `useNativeTitleBar = false`, or custom LookAndFeel — "
                                "child popup windows must look native to the plugin theme."
                            ),
                        })

    pics = _expand_pictures(pictures)
    for p in pics:
        hit = _detect_stock_juce_popup_in_png(p)
        if hit:
            issues.append({
                "kind": "stock-juce-popup-screenshot",
                "severity": "error",
                "file": os.path.basename(p),
                "line": 0,
                "msg": (
                    f"{os.path.basename(p)}: Stock JUCE slate-teal popup menu RGB {hit['popup_rgb']} detected on "
                    f"neutral canvas RGB {hit['canvas_rgb']} at box {hit['box']} ({hit['pixels']} px) — "
                    "attach custom LookAndFeel / `.withParentComponent(...)` so popups match the plugin theme."
                ),
            })
        dhit = _detect_stock_juce_dialog_in_png(p)
        if dhit:
            issues.append({
                "kind": dhit["kind"],
                "severity": "error",
                "file": os.path.basename(p),
                "line": 0,
                "msg": (
                    f"{os.path.basename(p)}: Unthemed child DialogWindow chrome detected at box {dhit['box']} "
                    f"(titlebar RGB {dhit['titlebar_rgb']}, interior RGB {dhit['interior_rgb']}, "
                    f"close-button px={dhit['close_btn_px']}) — theme child dialogs to match the plugin chassis "
                    "(no stock JUCE slate titlebar or red close button)."
                ),
            })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    res = {
        "check": "ui-popups",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-popups.json"), "w"), indent=2)
    lines = [
        f"# UI Popups Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} C++ files, {len(pics)} pictures. {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: popups are anchored locally and themed consistently with the plugin.")
    open(os.path.join(out_dir, "UI-POPUPS.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 3. EQ-FILTER-BEHAVIOR
def _check_eq_bottom_clamp_visual(pic_path, eq_rect=None):
    """Detect horizontal clamped EQ cut-filter runs sitting along the bottom plot border, skipping closed button/pill outlines."""
    try:
        from PIL import Image
        import numpy as np
        arr = np.asarray(Image.open(pic_path).convert("RGB"), dtype=np.float32)
    except Exception:
        return []
    H, W, _ = arr.shape
    rx0, rx1 = 0, W
    ry0, ry1 = int(H * 0.15), H - 4
    if eq_rect is not None:
        if isinstance(eq_rect, dict):
            rx, ry, rw, rh = int(eq_rect["x"]), int(eq_rect["y"]), int(eq_rect["w"]), int(eq_rect["h"])
        else:
            rx, ry, rw, rh = [int(v) for v in eq_rect]
        rx0, rx1 = max(0, rx), min(W, rx + rw)
        ry0, ry1 = max(0, ry), min(H - 4, ry + rh)
    cmax = arr.max(axis=2)
    cmin = arr.min(axis=2)
    sat = (cmax - cmin) / (cmax + 1e-6)
    luma = arr.mean(axis=2)
    curve = (cmax >= 120.0) & (sat >= 0.22)
    found = []
    seen_y = []
    for y in range(ry0, ry1):
        xs = np.where(curve[y, rx0:rx1])[0] + rx0
        if len(xs) < 24:
            continue
        diffs = np.diff(xs)
        splits = np.where(diffs > 2)[0]
        for sg in np.split(xs, splits + 1):
            s, e = int(sg[0]), int(sg[-1]) + 1
            if e - s < 24:
                continue
            nx0, nx1 = max(0, s - 12), min(W, e + 12)
            if int(curve[y + 3:min(H, y + 25), nx0:nx1].sum()) > 0:
                continue
            above_l = float(luma[max(0, y - 14):max(1, y - 4), s:e].mean())
            below_l = float(luma[min(H - 1, y + 3):min(H, y + 10), s:e].mean())
            if abs(above_l - below_l) < 8.0 or above_l >= 75.0 or below_l >= 65.0:
                continue
            l_rows = int(curve[max(0, y - 30):max(1, y - 2), max(0, s - 32):s + 4].any(axis=1).sum())
            r_rows = int(curve[max(0, y - 30):max(1, y - 2), max(0, e - 4):min(W, e + 32)].any(axis=1).sum())
            mid_s, mid_e = s + 4, e - 4
            up2 = int(curve[max(0, y - 2), mid_s:mid_e].sum()) if mid_e > mid_s + 12 else 99
            if max(l_rows, r_rows) >= 8 and up2 <= 3:
                run_rgb = np.median(arr[y, s:e], axis=0)
                # Filter 1: closed rectangle / rounded-rect button outline (matching horizontal top edge above run)
                is_closed_box = False
                if mid_e > mid_s + 12:
                    for ty in range(max(0, y - min(220, int(H * 0.30))), max(0, y - 6)):
                        same_top = curve[ty, mid_s:mid_e] & (np.max(np.abs(arr[ty, mid_s:mid_e] - run_rgb), axis=1) <= 60.0)
                        if float(same_top.mean()) >= 0.60:
                            is_closed_box = True
                            break
                if is_closed_box:
                    continue
                # Filter 2: same-color vertical walls rising from BOTH ends of the horizontal run (framed control/button/pill)
                wall_m = max(6, min(18, (e - s) // 6))
                y_w0, y_w1 = max(0, y - 40), max(1, y - 2)
                l_band = curve[y_w0:y_w1, max(0, s - wall_m):min(W, s + 4)] & (
                    np.max(np.abs(arr[y_w0:y_w1, max(0, s - wall_m):min(W, s + 4)] - run_rgb), axis=2) <= 60.0
                )
                r_band = curve[y_w0:y_w1, max(0, e - 4):min(W, e + wall_m)] & (
                    np.max(np.abs(arr[y_w0:y_w1, max(0, e - 4):min(W, e + wall_m)] - run_rgb), axis=2) <= 60.0
                )
                if int(l_band.any(axis=1).sum()) >= 6 and int(r_band.any(axis=1).sum()) >= 6:
                    continue
                if not any(abs(y - py) <= 4 for py in seen_y):
                    seen_y.append(y)
                    side = "Low Cut (left)" if r_rows >= l_rows else "High Cut (right)"
                    found.append((y, s, e, e - s, side))
    return found


REF_EQ_BAD_THICK_GLOW = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "eq-bad-thick-glow-curve.jpg")


def _check_eq_curve_thickness_visual(pic_path, eq_rect=None):
    """Detect bloated/neon-thick EQ curves exceeding the Pro-Q crisp line standard (~1.75-2.0 px logical, max 2.5 px)."""
    try:
        from PIL import Image
        import numpy as np
        arr = np.asarray(Image.open(pic_path).convert("RGB"), dtype=np.int16)
    except Exception:
        return None
    H, W, _ = arr.shape
    if H < 120 or W < 200:
        return None
    if eq_rect is not None:
        if isinstance(eq_rect, dict):
            rx, ry, rw, rh = int(eq_rect["x"]), int(eq_rect["y"]), int(eq_rect["w"]), int(eq_rect["h"])
        else:
            rx, ry, rw, rh = [int(v) for v in eq_rect]
        rx0, rx1 = max(0, rx), min(W, rx + rw)
        ry0, ry1 = max(0, ry), min(H, ry + rh)
    else:
        rx0, rx1 = int(W * 0.04), int(W * 0.96)
        ry0, ry1 = int(H * 0.14), int(H * 0.70)
    if rx1 <= rx0 + 40 or ry1 <= ry0 + 30:
        return None

    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    # Bright saturated curve strokes (green, cyan, gold, red, purple) — skips dark gridlines and neutral text
    bright_col = (cmax >= 165) & ((cmax - cmin) >= 55)
    cols = []
    for x in range(rx0, rx1, 4):
        ys = np.where(bright_col[ry0:ry1, x])[0]
        if not len(ys):
            continue
        segs = [s for s in np.split(ys, np.where(np.diff(ys) > 2)[0] + 1) if 1 <= (s[-1] - s[0] + 1) <= 14]
        if not segs:
            continue
        best = max(segs, key=lambda s: int(s[-1] - s[0] + 1))
        cols.append((x, int(best[-1] - best[0] + 1), float(0.5 * (best[0] + best[-1]))))
    # Require a horizontally continuous curve chain spanning >= 30% of the plot (ignores buttons, pills & meters)
    best_chain = []
    cur = []
    for it in cols:
        if cur and (it[0] - cur[-1][0] <= 16) and (abs(it[2] - cur[-1][2]) <= 24):
            cur.append(it)
        else:
            if len(cur) > len(best_chain):
                best_chain = cur
            cur = [it]
    if len(cur) > len(best_chain):
        best_chain = cur
    if len(best_chain) < 50:
        return None
    span_frac = (best_chain[-1][0] - best_chain[0][0]) / float(max(1, rx1 - rx0))
    if span_frac < 0.30:
        return None
    # Reject flat horizontal panel/button borders (a real EQ curve bends/slopes across frequency)
    c_arr = np.asarray([it[2] for it in best_chain], dtype=np.float64)
    if (float(c_arr.max() - c_arr.min()) < max(24.0, H * 0.04)) or (float(np.std(c_arr)) < 6.0):
        return None
    ar = np.asarray([it[1] for it in best_chain], dtype=np.float64)
    scale = max(1.0, W / 1200.0)
    med = float(np.median(ar))
    p75 = float(np.percentile(ar, 75))
    norm_med = med / scale
    if norm_med >= 2.30:
        return {
            "width_px": round(med, 2),
            "p75_px": round(p75, 2),
            "logical_px": round(norm_med, 2),
            "samples": len(best_chain),
            "span_frac": round(span_frac, 2),
            "scale": round(scale, 2),
        }
    return None


def audit_eq_filter_behavior(out_dir, source_dir=None, bundle=None, eq_config=None, require_eq=False, accepted=None, pictures=None, eq_rect=None, emulation_curve_override=False):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []
    emul_override = bool(emulation_curve_override or (isinstance(eq_config, dict) and eq_config.get("emulation_curve_override")))

    eq_ui_files = []
    eq_dsp_files = []
    cut_lock_rx = re.compile(
        r"(?:HighPass|LowPass|LowCut|HighCut|==\s*2\s*\|\|\s*t\s*==\s*4)[^\n?]{0,140}(?:\n[^\n?]{0,60})?\?\s*(?:zeroY|gainToY\s*\(\s*0(?:\.0f?)?\s*[,)])"
    )

    for rel, _, _, code_lines, stripped in files:
        norm_rel = rel.replace("\\", "/")
        if re.search(r"(?:^|/)(?:Tests|RestartTests|tests)/", norm_rel) or norm_rel.endswith(("_test.cpp", "_tests.cpp")):
            continue
        has_cut_names = bool(re.search(r"(HighPass|LowCut)", stripped) and re.search(r"(LowPass|HighCut)", stripped))
        if not has_cut_names:
            continue
        if re.search(r"(gainToY|yToGain|paint\s*\(|mouseDrag)", stripped):
            eq_ui_files.append((rel, code_lines, stripped))
            for m in cut_lock_rx.finditer(stripped):
                ln = stripped[:m.start()].count("\n") + 1
                issues.append({
                    "kind": "cut-filter-flat-lock",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: Low Cut (High Pass) / High Cut (Low Pass) node Y-position is locked flat to `0 dB` (`zeroY`) "
                        "instead of tracking the resonant curve peak (`Q` bend). Vertical drag on a cut filter must bend the cutoff "
                        "knee up/down via `Q` and keep the dot seated on the curve."
                    ),
                })
            has_drag = bool(re.search(r"(mouseDrag|yToGain)", stripped))
            updates_q_on_cut = bool(
                re.search(r"(HighPass|LowPass|LowCut|HighCut)[\s\S]{0,400}(?:\bQ\b|\"Q\"|\.q\b|setQ)", stripped)
                or re.search(r"\bisCut\w*\s*\([^)]*\)[\s\S]{0,250}(?:\bQ\b|\"Q\"|\.q\b|setQ)", stripped)
            )
            if has_drag and not updates_q_on_cut:
                issues.append({
                    "kind": "cut-filter-no-q-drag",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": (
                        f"{rel}: EQ band drag handler does not adjust `Q` resonance when dragging HighPass (Low Cut) or "
                        "LowPass (High Cut) vertically — base-level EQ standard requires vertical drag on cut filters to bend resonance."
                    ),
                })
            # Double-click on an existing EQ band dot must turn off / remove the band (not only add on blank canvas)
            m_dc = re.search(r"void\s+(?:[A-Za-z_]\w*::)*mouseDoubleClick\s*\([^\)]*\)[^{]*\{([\s\S]{0,1600})", stripped)
            if not m_dc:
                issues.append({
                    "kind": "eq-doubleclick-no-remove",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": (
                        f"{rel}: EQ graph lacks `mouseDoubleClick` handler — users must be able to double-click a frequency dot to turn it off/remove it "
                        "(as well as double-click empty canvas to add one)."
                    ),
                })
            else:
                dc_body = m_dc.group(1)
                ln_dc = stripped[:m_dc.start()].count("\n") + 1
                has_hit_remove = bool(
                    re.search(r"(hitPoint|hitTest|dotAt|std::hypot|std::sqrt|distSq|selectedBand|delete|remove|setBool.*false|\"Used\".*false|\"on\".*0)", dc_body, re.I)
                    and re.search(r"(false|0\.0f?|0\b|remove|delete|disable)", dc_body, re.I)
                )
                if not has_hit_remove:
                    issues.append({
                        "kind": "eq-doubleclick-no-remove",
                        "severity": "error",
                        "file": rel,
                        "line": ln_dc,
                        "msg": (
                            f"{rel}:{ln_dc}: `mouseDoubleClick` adds new EQ bands on empty space, but does NOT hit-test existing dots to "
                            "disable/remove them on double-click (MBS/Pro-Q standard: double-clicking an active dot turns it off)."
                        ),
                    })

            # Check EQ curve plotting loops for bottom-clamping (Low Cut & High Cut must drop off bottom edge, never flatten horizontally)
            def _extract_braced(txt, brace_pos):
                depth = 0
                for idx in range(brace_pos, min(len(txt), brace_pos + 6000)):
                    ch = txt[idx]
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            return txt[brace_pos:idx + 1]
                return txt[brace_pos:brace_pos + 1200]

            clamp_inline_rx = re.compile(
                r"(?:jlimit|std::clamp)\s*\([^;]{0,120}(?:0(?:\.0f?)?\s*,\s*1(?:\.0f?)?|y0\b|top_?\b(?!\s*-\s*\d{2,})|plotTop\b|bounds\.getY)"
            )
            ymap_call_rx = re.compile(r"\b(gainToY|dbToY|yForDb|yOfDb|yAtDb|db2y|yOf)\s*\(")
            helper_clamp_rx = re.compile(
                r"(?:jlimit\s*\(\s*0(?:\.0f?)?\s*,\s*1(?:\.0f?)?"
                r"|std::clamp\s*\([^,]+,\s*0(?:\.0f?)?\s*,\s*1(?:\.0f?)?"
                r"|jlimit\s*\(\s*(?:y0|top_?|plotTop|gridTop)\s*,"
                r"|std::clamp\s*\([^,]+,\s*(?:y0|top_?|plotTop|gridTop)\s*,"
                r"|jlimit\s*\(\s*-\s*(?:1[2-9]|2[0-9]|3[0-6])(?:\.\d+)?f?"
                r"|std::clamp\s*\([^,]+,\s*-\s*(?:1[2-9]|2[0-9]|3[0-6])(?:\.\d+)?f?)"
            )
            flagged_clamps = set()
            has_curve_loop_subrect = False
            first_curve_ln = None

            for m_for in re.finditer(r"\bfor\s*\([^)]*\)\s*(?:\{|[^\n;]*\{)?", stripped):
                tail_slice = stripped[m_for.end():m_for.end() + 1200]
                if "{" in m_for.group(0):
                    loop_body = _extract_braced(stripped, stripped.rfind("{", m_for.start(), m_for.end() + 1))
                else:
                    nl_or_brace = re.search(r"\{", tail_slice)
                    if nl_or_brace and nl_or_brace.start() < 120:
                        loop_body = _extract_braced(stripped, m_for.end() + nl_or_brace.start())
                    else:
                        loop_body = tail_slice[:400]
                if not re.search(r"(getMagnitudeDb|getBandMagnitudeDb|magnitudeDb|responseDb|evalEq|totalCurve|curvePath|eqCurve|bandFill|bandDb|sumDb)", loop_body):
                    continue
                if not re.search(r"\.(?:lineTo|quadraticTo|cubicTo)\s*\(", loop_body):
                    continue

                ln_loop = stripped[:m_for.start()].count("\n") + 1
                if first_curve_ln is None:
                    first_curve_ln = ln_loop
                if re.search(r"(\bx0\b|\by0\b|plotRect|eqBounds|Unclamped|Raw)", loop_body):
                    has_curve_loop_subrect = True

                if clamp_inline_rx.search(loop_body) and ("inline", ln_loop) not in flagged_clamps:
                    flagged_clamps.add(("inline", ln_loop))
                    issues.append({
                        "kind": "cut-filter-bottom-clamp",
                        "severity": "error",
                        "file": rel,
                        "line": ln_loop,
                        "msg": (
                            f"{rel}:{ln_loop}: EQ curve loop directly clamps Y/norm inside the plot loop. "
                            "For both Low Cut (High Pass) and High Cut (Low Pass) filters, clamping Y causes the curve to bend sideways into a "
                            "horizontal line along the bottom border instead of dropping straight off the bottom edge. "
                            "Use an unclamped dB->Y mapping (safety floor <= -96 dB) and clip the plot rect with `g.reduceClipRegion(...)`."
                        ),
                    })

                for m_ym in ymap_call_rx.finditer(loop_body):
                    fn = m_ym.group(1)
                    if fn.endswith(("Unclamped", "Raw", "Curve")):
                        continue
                    if ("fn", fn) in flagged_clamps:
                        continue
                    m_def = re.search(rf"\b{re.escape(fn)}\s*\([^)]*\)(?:\s*const)?(?:\s*noexcept)?\s*\{{", stripped)
                    if m_def:
                        h_body = _extract_braced(stripped, m_def.end() - 1)
                        if helper_clamp_rx.search(h_body):
                            flagged_clamps.add(("fn", fn))
                            ln_call = stripped[:m_for.start()].count("\n") + 1
                            issues.append({
                                "kind": "cut-filter-bottom-clamp",
                                "severity": "error",
                                "file": rel,
                                "line": ln_call,
                                "msg": (
                                    f"{rel}:{ln_call}: EQ response curve maps dB->Y via clamped `{fn}` (clamps to plot bottom/ceiling). "
                                    "For both Low Cut (High Pass) and High Cut (Low Pass) filters, clamping Y causes the curve to bend sideways into a "
                                    "horizontal floor line instead of dropping straight off the bottom edge. "
                                    "Fix: map curve Y with an unclamped helper (e.g., `gainToYUnclamped`, wide safety floor <= -96 dB) and clip the EQ "
                                    "plot rect with `g.reduceClipRegion(...)` (Pro-Q standard)."
                                ),
                            })

            if has_curve_loop_subrect and first_curve_ln is not None and not re.search(r"reduceClipRegion", stripped):
                issues.append({
                    "kind": "eq-curve-missing-clip",
                    "severity": "error",
                    "file": rel,
                    "line": first_curve_ln,
                    "msg": (
                        f"{rel}:{first_curve_ln}: EQ curve renders inside a sub-rect without `g.reduceClipRegion(...)` — clip the EQ plot rect "
                        "so unclamped Low Cut / High Cut curves exit cleanly at the bottom border without bleeding over adjacent controls."
                    ),
                })

            # Pro-Q EQ line-weight standard (default unless explicit emulation_curve_override=True)
            if not emul_override:
                main_curve_rx = re.compile(r"\b(totalCurve|curvePath|eqCurve|compositeCurve|sumCurve|responsePath|eqPath|masterCurve)\b", re.I)
                band_curve_rx = re.compile(r"\b(bandCurve|bandPath|singleBand|dynCurve|dynPath|previewCurve)\b", re.I)
                stroke_rx = re.compile(r"strokePath\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,[^;]{0,160}?PathStrokeType\s*\(\s*(\d+(?:\.\d+)?)f?\b")
                for m_st in stroke_rx.finditer(stripped):
                    pvar = m_st.group(1)
                    width_val = float(m_st.group(2))
                    ln_st = stripped[:m_st.start()].count("\n") + 1
                    if main_curve_rx.search(pvar) and width_val > 2.5:
                        issues.append({
                            "kind": "eq-curve-too-thick",
                            "severity": "error",
                            "file": rel,
                            "line": ln_st,
                            "msg": (
                                f"{rel}:{ln_st}: Main EQ curve `{pvar}` stroked at `{width_val:g} px` (> 2.5 px). "
                                "Pro-Q standard requires a crisp `1.75–2.0 px` composite EQ curve (max `2.5 px`), "
                                "no chunky/neon strokes — use `emulation_curve_override` only when emulating another device."
                            ),
                        })
                    elif band_curve_rx.search(pvar) and width_val > 2.0:
                        issues.append({
                            "kind": "eq-band-curve-too-thick",
                            "severity": "warn",
                            "file": rel,
                            "line": ln_st,
                            "msg": (
                                f"{rel}:{ln_st}: Individual EQ band curve `{pvar}` stroked at `{width_val:g} px` (> 2.0 px). "
                                "Pro-Q standard keeps individual band curves as hairlines (`1.0–1.5 px`), thinner than the composite curve."
                            ),
                        })
                # Also catch named PathStrokeType variables passed to strokePath(totalCurve, strokeVar)
                for m_st2 in re.finditer(r"strokePath\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*[\),]", stripped):
                    pvar, svar = m_st2.group(1), m_st2.group(2)
                    if not (main_curve_rx.search(pvar) or band_curve_rx.search(pvar)):
                        continue
                    m_def = re.search(rf"\b{re.escape(svar)}\s*(?:\(\s*(\d+(?:\.\d+)?)f?\b|[^;]{{0,80}}PathStrokeType\s*\(\s*(\d+(?:\.\d+)?)f?\b)", stripped)
                    if m_def:
                        wv = float(m_def.group(1) or m_def.group(2))
                        ln_st = stripped[:m_st2.start()].count("\n") + 1
                        if main_curve_rx.search(pvar) and wv > 2.5:
                            issues.append({
                                "kind": "eq-curve-too-thick",
                                "severity": "error",
                                "file": rel,
                                "line": ln_st,
                                "msg": (
                                    f"{rel}:{ln_st}: Main EQ curve `{pvar}` uses `{svar}` at `{wv:g} px` (> 2.5 px). "
                                    "Pro-Q standard requires `1.75–2.0 px` (max `2.5 px`) unless `emulation_curve_override` is enabled."
                                ),
                            })
                        elif band_curve_rx.search(pvar) and wv > 2.0:
                            issues.append({
                                "kind": "eq-band-curve-too-thick",
                                "severity": "warn",
                                "file": rel,
                                "line": ln_st,
                                "msg": (
                                    f"{rel}:{ln_st}: Individual EQ band curve `{pvar}` uses `{svar}` at `{wv:g} px` (> 2.0 px). "
                                    "Pro-Q standard uses `1.0–1.5 px` hairlines."
                                ),
                            })

        # Check DSP cut-filter files that manage parametric/graphic EQ slopes (skip fixed-slope hardware console models)
        has_parametric_slopes = bool(re.search(r"(dB/oct|Slope|slopeDb|order\s*=.*round)", stripped))
        if has_parametric_slopes and re.search(r"(b0\s*=|makeHighPass|makeLowPass|Coefficients|recomputeBand)", stripped):
            eq_dsp_files.append((rel, code_lines, stripped))
            uses_q = bool(re.search(r"(secQ|params\.q|\bq\b|resonance|bp\.q|qVal)", stripped))
            uses_slope = bool(re.search(r"(slope|order|numSections|stage)", stripped, re.I))
            if not uses_q:
                issues.append({
                    "kind": "cut-filter-dsp-fixed-q",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": f"{rel}: HighPass/LowPass DSP coefficient calculation ignores user `Q` resonance.",
                })
            if not uses_slope:
                issues.append({
                    "kind": "cut-filter-dsp-fixed-slope",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": f"{rel}: HighPass/LowPass DSP calculation does not support cascaded variable slope (`12..96 dB/oct`).",
                })

    # Optional live main-path DSP check if bundle & eq_config provided
    live_checked = False
    if bundle and eq_config and os.path.exists(bundle):
        live_checked = True
        try:
            import numpy as np
            sys.path.insert(0, AIM_VER_DIR)
            import bench as B
            bh = os.path.join(AIM_VER_DIR, "bin", "BenchHost")
            sr = 48000
            dur = 1.5
            n = int(sr * dur)
            t = np.arange(n) / sr
            fc = float(eq_config.get("test_fc", 200.0))
            probe = 0.2 * np.sin(2 * np.pi * fc * t)
            in_wav = os.path.join(out_dir, "eq_fc_probe.wav")
            B.write_wav(in_wav, np.stack([probe, probe], 1), sr)
            base_sets = list(eq_config.get("base_sets") or [])
            lo_sets = base_sets + list(eq_config.get("q_low_sets") or [])
            hi_sets = base_sets + list(eq_config.get("q_high_sets") or [])
            out_lo = os.path.join(out_dir, "eq_q_low.wav")
            out_hi = os.path.join(out_dir, "eq_q_high.wav")
            c1 = [bh, "render", bundle, "--rate", str(sr)] + [x for kv in lo_sets for x in ("--set", kv)] + [in_wav, out_lo]
            c2 = [bh, "render", bundle, "--rate", str(sr)] + [x for kv in hi_sets for x in ("--set", kv)] + [in_wav, out_hi]
            r1 = subprocess.run(c1, capture_output=True, text=True, timeout=120)
            r2 = subprocess.run(c2, capture_output=True, text=True, timeout=120)
            if r1.returncode == 0 and r2.returncode == 0:
                a, _ = B.read_wav(out_lo)
                b, _ = B.read_wav(out_hi)
                sl = slice(int(0.5 * sr), n)
                rms_lo = 20 * math.log10(max(1e-12, float(np.sqrt(np.mean(a[sl] ** 2)))))
                rms_hi = 20 * math.log10(max(1e-12, float(np.sqrt(np.mean(b[sl] ** 2)))))
                delta = rms_hi - rms_lo
                min_delta = float(eq_config.get("min_q_bump_db", 2.0))
                if delta < min_delta:
                    issues.append({
                        "kind": "eq-dsp-q-flat",
                        "severity": "error",
                        "file": os.path.basename(bundle),
                        "line": 0,
                        "msg": (
                            f"Live EQ cut-filter Q sweep at {fc} Hz produced only {delta:+.2f} dB bump "
                            f"(expected >= +{min_delta:.1f} dB resonant bend)."
                        ),
                    })
        except Exception as e:
            issues.append({
                "kind": "eq-dsp-probe-error",
                "severity": "warn",
                "file": os.path.basename(bundle),
                "line": 0,
                "msg": f"Live EQ probe error: {e}",
            })

    pic_paths = _expand_pictures(pictures)
    for pp in pic_paths:
        for y_px, x0_px, x1_px, run_len, side in _check_eq_bottom_clamp_visual(pp, eq_rect=eq_rect):
            issues.append({
                "kind": "cut-filter-bottom-clamp-visual",
                "severity": "error",
                "file": os.path.basename(pp),
                "line": int(y_px),
                "msg": (
                    f"{os.path.basename(pp)} (y={y_px}, x={x0_px}..{x1_px}, len={run_len}px): {side} EQ curve flattens into a "
                    "horizontal line along the bottom border instead of continuing straight down off the plot (`<= -200 dB` unclamped "
                    "Y-mapping + `g.reduceClipRegion`)."
                ),
            })
        if not emul_override:
            th = _check_eq_curve_thickness_visual(pp, eq_rect=eq_rect)
            if th:
                issues.append({
                    "kind": "eq-curve-too-thick-visual",
                    "severity": "error",
                    "file": os.path.basename(pp),
                    "line": 0,
                    "msg": (
                        f"{os.path.basename(pp)}: EQ curve stroke looks overly thick/chunky "
                        f"(median {th['width_px']} px, p75 {th['p75_px']} px, normalized ~{th['logical_px']} px logical @ {th['scale']}x "
                        f"across {th['samples']} columns). Pro-Q standard requires crisp `1.75–2.0 px` logical strokes (`<= 2.5 px`) "
                        f"— ref bad example: `{os.path.basename(REF_EQ_BAD_THICK_GLOW)}`. "
                        "Use `emulation_curve_override` only when emulating another device."
                    ),
                })

    if require_eq and not eq_ui_files and not eq_dsp_files and not live_checked and not pic_paths:
        issues.append({
            "kind": "missing-eq-band-ui",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": "`require_eq` is enabled, but no EQ band UI/DSP cut-filter handling was found in source.",
        })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    if not eq_ui_files and not eq_dsp_files and not live_checked and not pic_paths and clean:
        note = "no EQ cut-filter UI found (skipped cleanly)"
    else:
        note = f"checked {len(eq_ui_files)} EQ UI file(s), {len(eq_dsp_files)} DSP file(s), {len(pic_paths)} pic(s)"
    res = {
        "check": "eq-filter-behavior",
        "eq_ui_files": [x[0] for x in eq_ui_files],
        "eq_dsp_files": [x[0] for x in eq_dsp_files],
        "emulation_curve_override": emul_override,
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "summary_note": note,
        "reference_bad_thick_curve": REF_EQ_BAD_THICK_GLOW,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "eq-filter-behavior.json"), "w"), indent=2)
    lines = [
        f"# EQ Filter Behavior Audit: {'PASS' if clean else 'FAIL'}",
        f"{note}. {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: Low Cut / High Cut filters support resonant Q bending and variable slopes.")
    open(os.path.join(out_dir, "EQ-FILTER-BEHAVIOR.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 4. UI-BRAND-HYGIENE
def audit_ui_brand_hygiene(
    out_dir,
    source_dir=None,
    pictures=None,
    product="",
    accepted=None,
    accepted_icons=None,
    forbidden_brands=None,
):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    prod_low = (product or "").lower()
    brands = []
    for b in list(DEFAULT_FORBIDDEN_BRANDS) + list(forbidden_brands or []):
        bl = b.strip().lower()
        if bl and bl not in prod_low:
            brands.append(bl)
    brand_rxs = [(b, re.compile(r"(?<![A-Za-z0-9])" + re.escape(b) + r"(?![A-Za-z0-9])", re.I)) for b in brands]

    ui_draw_rx = re.compile(r"(drawText|drawFittedText|setText|setButtonText|setTooltip|Word\s*\{|Word\{)")
    approved_brand_rx = re.compile(r"(DaneAudioAboutPanel|BrandImages|FullPageBrand|MBSAbout)", re.I)

    # Track binary/grid icon patterns in header/brand files
    icon_grid_rx = re.compile(r"\b(bits|matrix|grid|dots)\s*\[")
    procedural_mark_rx = re.compile(r"\b(fillRoundedRectangle|drawEllipse|fillEllipse)\b")
    header_file_rx = re.compile(r"(Header|TopBar|Brand|Logo|Title|Masthead)", re.I)

    for rel, _, raw_lines, code_lines, stripped in files:
        # 1) Third-party / reference brand leaks in actual rendered UI strings
        for ln, line in enumerate(code_lines, 1):
            if '"' not in line:
                continue
            is_ui_str = bool(ui_draw_rx.search(line) or "Values.inc" in rel or (ln > 1 and ui_draw_rx.search(code_lines[ln - 2])))
            if not is_ui_str:
                continue
            for lit in re.findall(r'"((?:[^"\\\n]|\\.)*)"', line):
                for bname, rx in brand_rxs:
                    if rx.search(lit):
                        issues.append({
                            "kind": "brand-leak",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Third-party/reference brand `{bname}` leaked into user-facing UI text "
                                f"(`{lit[:60]}`). Remove reference branding and use Dane Audio's own product identity."
                            ),
                        })

        # 2) Unapproved non-typographic graphic icon / emblem next to brand header
        if header_file_rx.search(rel) and not approved_brand_rx.search(rel):
            if approved_brand_rx.search(stripped):
                continue
            # Look for grid/matrix arrays drawn as shapes OR brand-zone procedural loops
            m_grid = icon_grid_rx.search(stripped)
            if m_grid and procedural_mark_rx.search(stripped):
                # find approximate line in code_lines
                hit_ln = 1
                for ln, line in enumerate(code_lines, 1):
                    if icon_grid_rx.search(line):
                        hit_ln = ln
                        break
                sig = f"{os.path.basename(rel)}:{m_grid.group(1)}-matrix"
                issues.append({
                    "kind": "unapproved-icon",
                    "severity": "error",
                    "needs_approval": True,
                    "icon_id": sig,
                    "file": rel,
                    "line": hit_ln,
                    "msg": (
                        f"NEEDS_APPROVAL [ask Dane] ({sig}): Unapproved procedural grid/matrix graphic icon `{m_grid.group(0)}` "
                        f"found in `{rel}:{hit_ln}`. Ask Dane whether to KEEP this icon (and approve it in `accepted_icons`), "
                        "REMOVE it, or REPLACE it with an approved Dane Audio brand asset."
                    ),
                })

    # 3) Picture OCR checks (brand leaks + binary/icon header tokens read as text)
    pics = _expand_pictures(pictures)
    bin_ocr_rx = re.compile(r"^[01OIl|]{3,}(?:\s+[01OIl|]{3,})*$")
    for p in pics:
        o = _ocr_picture(p)
        bname = os.path.basename(p)
        H = max(1.0, float(o.get("height") or 400.0))
        W = max(1.0, float(o.get("width") or 800.0))
        for t in o.get("texts", []):
            txt = (t.get("text") or "").strip()
            if not txt:
                continue
            for ref_brand, rx in brand_rxs:
                if rx.search(txt):
                    issues.append({
                        "kind": "brand-leak-ocr",
                        "severity": "error",
                        "file": bname,
                        "line": 0,
                        "msg": f"{bname}: OCR detected third-party brand `{ref_brand}` in `{txt[:60]}`.",
                    })
            if float(t.get("y", 9999)) < H * 0.18 and float(t.get("x", 9999)) < W * 0.25:
                if bin_ocr_rx.match(txt):
                    sig = f"{bname}:ocr-binary-grid"
                    issues.append({
                        "kind": "unapproved-icon-ocr",
                        "severity": "error",
                        "needs_approval": True,
                        "icon_id": sig,
                        "file": bname,
                        "line": 0,
                        "msg": (
                            f"NEEDS_APPROVAL [ask Dane] ({sig}): Unapproved non-typographic binary/grid mark read in header of "
                            f"`{bname}` (`{txt}`). Ask Dane whether to KEEP, REMOVE, or REPLACE it with an approved Dane Audio mark."
                        ),
                    })

    # Filter signed-off accepted_icons and accepted regexes
    acc_icons = [re.compile(x["match"] if isinstance(x, dict) else str(x), re.I) for x in (accepted_icons or [])]
    filtered = []
    for iss in issues:
        if iss.get("needs_approval"):
            hay = f"{iss.get('icon_id', '')} {iss['msg']}"
            if any(rx.search(hay) for rx in acc_icons):
                continue
        filtered.append(iss)

    kept, suppressed = _apply_accepted(filtered, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    needs_app = [i for i in kept if i.get("needs_approval")]
    clean = len(errs) == 0
    res = {
        "check": "ui-brand-hygiene",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
        "errors": len(errs),
        "needs_approval": len(needs_app),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-brand-hygiene.json"), "w"), indent=2)
    lines = [
        f"# UI Brand Hygiene Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} C++ files, {len(pics)} pictures. {len(errs)} errors ({len(needs_app)} awaiting Dane approval).",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: no leaked third-party brands or unapproved header icons found.")
    open(os.path.join(out_dir, "UI-BRAND-HYGIENE.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 5. UI-SPECTRUM (anti-boxy Pro-Q 3 smooth FFT)
REF_DISPLAY_STANDARDS = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "DISPLAY-STANDARDS.md")
REF_WAVEFORM_LEFT_CYCLE = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "waveform-left-cycle-standard.jpg")
REF_SPECTRUM_GOOD_BAD = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "spectrum-good-proq3-vs-bad-dc.png")
REF_SPECTRUM_OPTION_A = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "spectrum-option-a-gaussian.png")
REF_SPECTRUM_BOXY = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "spectrum-bad-boxy-example.png")
REF_KICK_WAV = os.path.join(AIM_VER_DIR, "signals", "ref-kick-lonlioni-04.wav")
REF_KICK_LOOP_WAV = os.path.join(AIM_VER_DIR, "signals", "ref-kick-lonlioni-04-120bpm.wav")


def _detect_skyscraper_blocks(png_path, max_chroma=42):
    """Detect faint or tinted flat-top boxcar skyscrapers with sheer vertical flanks against dark spectrum canvas."""
    try:
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.int16)
    except Exception:
        return []
    H, W = im.shape[0], im.shape[1]
    if H < 80 or W < 120:
        return []
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    chroma = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    luma = (r + g + b) // 3
    y_lo, y_hi = int(H * 0.18), int(H * 0.90)
    max_run = int(W * 0.45)
    min_run = max(10, int(W * 0.016))
    plateaus = {}

    roof = np.zeros((H, W), dtype=bool)
    if H > 18:
        top_l = luma[6:-8, :]
        abv_l = luma[1:-13, :]
        ins_l = luma[12:-2, :]
        roof[6:-8, :] = (abv_l <= 34) & (chroma[6:-8, :] <= max_chroma) & ((top_l - abv_l) >= 8) & ((top_l - ins_l) >= 5)

    for y in range(max(20, y_lo), min(H - 28, y_hi)):
        row = roof[y - 2] | roof[y - 1] | roof[y] | roof[y + 1]
        run = 0
        for x in range(W + 1):
            if x < W and row[x]:
                run += 1
            else:
                if min_run <= run <= max_run:
                    x0, x1 = x - run, x - 1
                    if x0 >= 8 and x1 + 8 < W:
                        mid0, mid1 = x0 + 2, max(x0 + 3, x1 - 1)
                        in_med = float(np.median(luma[y + 5:y + 22, mid0:mid1]))
                        out_l = float(np.median(luma[y + 5:y + 22, x0 - 7:x0 - 2]))
                        out_r = float(np.median(luma[y + 5:y + 22, x1 + 2:x1 + 7]))
                        sky_max = float(np.percentile(luma[y - 6:y - 2, x0:x1], 80))
                        if out_l <= 28 and out_r <= 28 and (in_med - out_l >= 5.0) and (in_med - out_r >= 5.0) and sky_max <= 34.0:
                            bkt = y // 8
                            if bkt not in plateaus or run > plateaus[bkt][2]:
                                plateaus[bkt] = (y, x0, run)
                run = 0
    return sorted(plateaus.values())


def _detect_boxy_spectrum_stairsteps(png_path):
    """Detect flat horizontal stair-step plateaus and flat-top boxcar skyscrapers on spectrum plots."""
    try:
        import numpy as np
        from PIL import Image
        im = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.int16)
    except Exception:
        return []
    H, W = im.shape[0], im.shape[1]
    if H < 80 or W < 120:
        return []
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    luma = (r + g + b) // 3
    y_lo, y_hi = int(H * 0.18), int(H * 0.90)
    max_run = int(W * 0.45)

    plateaus = {}
    neutral = (np.abs(r - g) < 10) & (np.abs(g - b) < 10) & (r >= 68) & (r <= 178)
    for y in range(max(4, y_lo), min(H - 4, y_hi)):
        row = neutral[y]
        run = 0
        for x in range(W):
            if row[x]:
                run += 1
            else:
                if 20 <= run <= max_run:
                    x0 = x - run
                    above_diff = float(np.median(luma[y, x0:x]) - np.median(luma[y - 3, x0:x]))
                    if above_diff >= 12.0:
                        bucket = y // 6
                        if bucket not in plateaus or run > plateaus[bucket][2]:
                            plateaus[bucket] = (y, x0, run)
                run = 0
        if 20 <= run <= max_run:
            x0 = W - run
            above_diff = float(np.median(luma[y, x0:W]) - np.median(luma[y - 3, x0:W]))
            if above_diff >= 12.0:
                bucket = y // 6
                if bucket not in plateaus or run > plateaus[bucket][2]:
                    plateaus[bucket] = (y, x0, run)

    for hit in _detect_skyscraper_blocks(png_path):
        bkt = hit[0] // 8
        if bkt not in plateaus or hit[2] > plateaus[bkt][2]:
            plateaus[bkt] = hit
    return sorted(plateaus.values())


def _audit_scrolling_scopes(files):
    """Audit time-domain scrolling level/GR/bass-control scopes (e.g. BassControl.h / ScopeView).

    Catches three Ozone-12-style scope regressions that FFT-only checks miss:
    1) scope-subbass-aliasing: <= 15 ms raw unsmoothed peak hops alias 35-45 Hz half-cycles (11-14 ms)
    2) jagged-scope-curve: straight lineTo() loops with no cubic/Catmull-Rom/quadratic smoothing
    3) blocky-scope-bars: stacked vertical addRectangle()/fillRect() bars instead of filled ribbon paths
    """
    scope_files = []
    issues = []

    hop_mul_re = re.compile(
        r"\b(?:scopeHop|telHop|histHop|envHop|hopSamples|scopeInterval|binSamples|pushHop)\s*=\s*[^;\n]*?"
        r"(?:\b(0?\.\d+)f?\s*\*\s*(?:sr|sampleRate|fs)\b|\b(?:sr|sampleRate|fs)\s*\*\s*(0?\.\d+)f?)",
        re.I,
    )
    hop_div_re = re.compile(
        r"\b(?:scopeHop|telHop|histHop|envHop|hopSamples|scopeInterval|binSamples|pushHop)\s*=\s*[^;\n]*?"
        r"\b(?:sr|sampleRate|fs)\s*/\s*(\d+(?:\.\d+)?)f?\b",
        re.I,
    )
    hop_ms_re = re.compile(r"\b(?:scopeHopMs|hopMs|binMs|telMs)\s*=\s*(\d+(?:\.\d+)?)f?\b", re.I)

    for rel, _, _, code_lines, stripped in files:
        is_scope_feed = bool(re.search(
            r"\b(scopeHop|telHop|histHop|envHop|scopeInterval|pushTel|scopeRing|scopeBuf|scopeHist|grHistory|levelHistory|lowScope|bassScope|preScope|postScope)\b",
            stripped,
            re.I,
        ))
        is_scope_ui = bool(
            re.search(
                r"\b(ScopeView|BassScope|LevelScope|GrScope|EnvScope|LowEndScope|ScrollingScope|scopeRing|scopeHist|grHistory|levelHistory|preDb|postDb|sustainPath|grPath)\b|LOW-END\s+OSCILLOSCOPE",
                stripped,
                re.I,
            )
            and re.search(r"(paint\s*\(|juce::Path|\bPath\b|lineTo\s*\(|addRectangle\s*\(|fillRect\s*\()", stripped)
        )
        if not (is_scope_feed or is_scope_ui):
            continue
        scope_files.append(rel)

        # 1) Sub-bass sampling aliasing (<= 15 ms raw peak hop without smoothed/peak-held envelope)
        if is_scope_feed:
            short_hop_ms = None
            short_hop_ln = 1
            for m in hop_mul_re.finditer(stripped):
                val = float(m.group(1) or m.group(2))
                if 0.0 < val <= 0.015:
                    short_hop_ms = val * 1000.0
                    short_hop_ln = stripped[:m.start()].count("\n") + 1
                    break
            if short_hop_ms is None:
                for m in hop_div_re.finditer(stripped):
                    denom = float(m.group(1))
                    if denom > 0 and (1000.0 / denom) <= 15.0:
                        short_hop_ms = 1000.0 / denom
                        short_hop_ln = stripped[:m.start()].count("\n") + 1
                        break
            if short_hop_ms is None:
                for m in hop_ms_re.finditer(stripped):
                    val = float(m.group(1))
                    if 0.0 < val <= 15.0:
                        short_hop_ms = val
                        short_hop_ln = stripped[:m.start()].count("\n") + 1
                        break
            if short_hop_ms is not None:
                has_raw_peak = bool(re.search(r"(std::max|fmax|std::abs|fabs)", stripped) and re.search(r"=\s*0(?:\.0)?f?\s*;", stripped))
                has_smooth_env = bool(re.search(
                    r"(std::exp\s*\(|expf\s*\(|peakHold|holdSamples|holdMs|holdTime|smoothEnv|envRelease|envDecay|ballistic|onePole|rmsRing|rmsBuf|slidingMax|peakEnv)",
                    stripped,
                    re.I,
                ))
                if has_raw_peak and not has_smooth_env:
                    issues.append({
                        "kind": "scope-subbass-aliasing",
                        "severity": "error",
                        "file": rel,
                        "line": short_hop_ln,
                        "msg": (
                            f"{rel}:{short_hop_ln}: Scrolling scope samples raw peak bins every {short_hop_ms:.1f} ms (<= 15 ms) "
                            "without a smoothed or peak-held envelope. A 35-45 Hz sub-bass half-cycle takes 11-14 ms, so steady bass "
                            "aliases into choppy valleys and spikes. Feed the scope from a >= 25 ms peak-held or exponential-smoothed envelope."
                        ),
                    })

        # 2) Jagged straight lineTo() curves on scrolling scope history
        if is_scope_ui:
            flagged_jagged = False
            for ln, line in enumerate(code_lines, 1):
                if re.search(r"\bfor\s*\(", line):
                    blk = "\n".join(code_lines[max(0, ln - 1):min(len(code_lines), ln + 25)])
                    if re.search(r"\.\s*lineTo\s*\(", blk) and not re.search(
                        r"(cubicTo|quadraticTo|catmull|createPathWithRoundedCorners|smoothCurve|addSmoothCurve)",
                        blk,
                        re.I,
                    ):
                        issues.append({
                            "kind": "jagged-scope-curve",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Scrolling scope path connects history points with hard straight `lineTo()` segments "
                                "and no cubic/Catmull-Rom/quadratic smoothing — produces jagged sawtooth traces instead of a smooth Ozone-style ribbon."
                            ),
                        })
                        flagged_jagged = True
                        break
            if flagged_jagged:
                pass

            # 3) Blocky stacked vertical addRectangle()/fillRect() bars instead of filled ribbon paths
            for ln, line in enumerate(code_lines, 1):
                if re.search(r"\bfor\s*\(", line):
                    blk = "\n".join(code_lines[max(0, ln - 1):min(len(code_lines), ln + 25)])
                    m_rect = re.search(r"\b(?:addRectangle|fillRect)\s*\(([^;\n]+)\)", blk)
                    if not m_rect:
                        continue
                    is_grid_or_tick = bool(re.search(r"\b(grid|tick|dbLine|axis|dbMark|drawText|led)\b", blk, re.I))
                    is_overlay_data = bool(re.search(r"\b(sustain|peak|gr|gain|lift|env|pre|post|scope|bin|hist)\b", blk, re.I))
                    if is_grid_or_tick and not is_overlay_data:
                        continue
                    # Skip thin 1-2px axis/grid lines
                    rect_args = m_rect.group(1)
                    if re.search(r",\s*(?:1(?:\.0+)?|2(?:\.0+)?)\s*f?\s*$", rect_args.strip()):
                        continue
                    issues.append({
                        "kind": "blocky-scope-bars",
                        "severity": "error",
                        "file": rel,
                        "line": ln,
                        "msg": (
                            f"{rel}:{ln}: Scrolling scope draws stacked vertical `addRectangle()`/`fillRect()` bars per bin. "
                            "Replace blocky bars with smooth filled continuous ribbon `Path`s between the pre and post curves "
                            "(e.g. for Sustain lift and Peak GR)."
                        ),
                    })
                    break

    return scope_files, issues


def audit_ui_spectrum(out_dir, source_dir=None, pictures=None, accepted=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    spec_ui_files = []
    fft_cfg_files = []

    for rel, _, _, code_lines, stripped in files:
        has_fft_draw = bool(
            re.search(r"(fftMag|scSpectrum|specPath|spectrumPath|paintSpectrum|dbAt\s*\(|\bspec\s*\[|\bshown\s*\[)", stripped)
            and re.search(r"(Path|lineTo|strokePath|fillCurve|yForDb|yFor\s*\(|paint)", stripped)
        )
        has_fft_cfg = bool(re.search(r"\b(kFftOrder|kFftSize|performFrequencyOnlyForwardTransform|dsp::FFT)\b", stripped))
        if has_fft_cfg:
            fft_cfg_files.append(rel)
            for m in re.finditer(r"\b(?:kFftOrder|fftOrder|order)\s*=\s*(\d+)", stripped):
                ord_val = int(m.group(1))
                if ord_val < 12:
                    ln = stripped[:m.start()].count("\n") + 1
                    issues.append({
                        "kind": "small-fft-order",
                        "severity": "error",
                        "file": rel,
                        "line": ln,
                        "msg": (
                            f"{rel}:{ln}: Spectrum FFT order is {ord_val} ({1 << ord_val} pts — coarse ~{48000 // (1 << ord_val)} Hz/bin), "
                            "causing wide boxy stair-steps in sub-bass (`20–150 Hz`). Use `order >= 12` (`>= 4096`, ideally `8192` / zero-padded) "
                            f"with Option A Gaussian log smoothing (`{REF_SPECTRUM_OPTION_A}`)."
                        ),
                    })
            for m in re.finditer(r"\bkFftSize\s*=\s*(\d+)\s*;", stripped):
                sz = int(m.group(1))
                if sz < 4096:
                    ln = stripped[:m.start()].count("\n") + 1
                    issues.append({
                        "kind": "small-fft-size",
                        "severity": "error",
                        "file": rel,
                        "line": ln,
                        "msg": f"{rel}:{ln}: Spectrum FFT size `kFftSize = {sz}` is under `4096` — too coarse for smooth low-end spectrum curves.",
                    })
            # Check for unweighted fractional-octave "boxcar" bin averaging loops (flat-top skyscraper blocks on tonal signals)
            for ln, line in enumerate(code_lines, 1):
                if re.search(r"\bfor\s*\(\s*int\s+\w+\s*=\s*(?:k0|b0|loBin|bin0|startBin)\s*;", line):
                    blk = "\n".join(code_lines[max(0, ln - 4):min(len(code_lines), ln + 6)])
                    has_unweighted_avg = bool(re.search(r"(acc|pw|sum|pwr)\s*\+=|/\s*(?:n|\(\s*(?:k1|b1)\s*-\s*(?:k0|b0)\s*\+\s*1\s*\))", blk))
                    has_bell_kernel = bool(re.search(r"(std::exp\s*\(|expf\s*\(|gauss|gaussian|0\.085|log2\s*\()", blk, re.I)) and bool(re.search(r"(std::exp|expf|gauss)", blk, re.I))
                    if has_unweighted_avg and not has_bell_kernel:
                        issues.append({
                            "kind": "boxcar-bin-averaging",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Unweighted rectangular ('boxcar') FFT bin averaging creates flat-top skyscraper cliffs on tonal signals. "
                                "Use Dane's Option A Smooth Musical standard: Gaussian log-frequency weighting (`sigma = 0.085` octaves, "
                                "`w = std::exp(-0.5f * (dOct / 0.085f) * (dOct / 0.085f))`) summed across weighted bins "
                                f"(reference: `{REF_SPECTRUM_OPTION_A}`)."
                            ),
                        })

        if has_fft_draw:
            spec_ui_files.append(rel)
            last_int_bin_ln = -10
            for ln, line in enumerate(code_lines, 1):
                if re.search(r"if\s*\(\s*(?:spec|shown)\s*\[[^\]]+\]\s*<\s*-\d+(?:\.\d+)?f?\s*\)\s*continue\s*;", line):
                    issues.append({
                        "kind": "spectrum-floor-skip-bridge",
                        "severity": "warn",
                        "file": rel,
                        "line": ln,
                        "msg": (
                            f"{rel}:{ln}: Spectrum draw skips bins below floor (`continue;`), which draws straight diagonal bridges "
                            "between peaks instead of dropping smoothly to the floor. Clamp quiet bins cleanly to plot bottom."
                        ),
                    })
                if re.search(r"int\s+bin\s*=", line):
                    ctx = "\n".join(code_lines[max(0, ln - 1):min(len(code_lines), ln + 3)])
                    if re.search(r"\(\s*int\s*\)\s*(?:std::round\s*)?\(", ctx) and not re.search(r"\b(frac|lerp|interp|cubic|spline|bin1|bin2|jmap)\b", ctx, re.I):
                        if ln - last_int_bin_ln > 2:
                            last_int_bin_ln = ln
                            issues.append({
                                "kind": "boxy-integer-bin-lookup",
                                "severity": "error",
                                "file": rel,
                                "line": ln,
                                "msg": (
                                    f"{rel}:{ln}: Boxy spectrum bug — nearest-neighbor integer FFT bin lookup without fractional/cubic interpolation "
                                    "creates wide horizontal stair-steps at low frequencies. Interpolate quadratically/cubically across log-frequency bins "
                                    f"(reference: `{REF_SPECTRUM_GOOD_BAD}`)."
                                ),
                            })
                if re.search(r"\bfor\s*\([^;\n]*;\s*[^;\n]*;\s*px\s*\+=\s*([3-9]|\d{2,})\b", line):
                    # Check nearby specPath loop body for smoothing
                    blk = "\n".join(code_lines[max(0, ln - 1):min(len(code_lines), ln + 25)])
                    if "specPath" in blk and "lineTo" in blk and not re.search(r"(cubicTo|quadraticTo|createPathWithRoundedCorners|catmull)", blk, re.I):
                        issues.append({
                            "kind": "unsmoothed-polygon-spectrum",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Spectrum path steps coarsely (`px += 3+`) with raw `lineTo` polygon segments and no cubic/Catmull-Rom "
                                "curve smoothing — renders boxy steps instead of a fluid Pro-Q 3 trace."
                            ),
                        })
                if re.search(r"(fftMag|xToFreq|f\s*\*.*N\s*/\s*48000)", line) and "48000" in line and "sampleRate" not in "\n".join(code_lines[max(0, ln - 6):ln + 2]):
                    issues.append({
                        "kind": "hardcoded-fft-sr",
                        "severity": "warn",
                        "file": rel,
                        "line": ln,
                        "msg": f"{rel}:{ln}: Spectrum FFT frequency mapping hardcodes `48000.0` instead of active `sampleRate`.",
                    })

    pics = _expand_pictures(pictures)
    for p in pics:
        sky_hits = _detect_skyscraper_blocks(p)
        hits = _detect_boxy_spectrum_stairsteps(p)
        if sky_hits or len(hits) >= 2:
            top_hit = (sky_hits or hits)[0]
            issues.append({
                "kind": "boxy-stairstep-spectrum",
                "severity": "error",
                "file": os.path.basename(p),
                "line": 0,
                "msg": (
                    f"{os.path.basename(p)}: Boxy flat-top / skyscraper spectrum detected "
                    f"({len(hits)} plateau(s), top y={top_hit[0]} w={top_hit[2]}px). Use FFT >= 4096 with Dane's Option A Smooth Musical "
                    f"Gaussian log weighting (`sigma = 0.085` octaves; `{REF_SPECTRUM_OPTION_A}`) and smooth spline rendering."
                ),
            })

    scroll_files, scroll_issues = _audit_scrolling_scopes(files)
    issues.extend(scroll_issues)

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    note = f"{len(spec_ui_files)} spectrum UI file(s), {len(fft_cfg_files)} FFT file(s), {len(pics)} picture(s)"
    if scroll_files:
        note += f", {len(scroll_files)} scrolling scope file(s)"
    res = {
        "check": "ui-spectrum",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
        "scrolling_scope_files": scroll_files,
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "summary_note": note,
        "reference_standards": REF_DISPLAY_STANDARDS,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-spectrum.json"), "w"), indent=2)
    lines = [
        f"# UI Spectrum Smoothness Audit: {'PASS' if clean else 'FAIL'}",
        f"Checked {note}. {len(errs)} errors, {len(warns)} warnings.",
        f"Reference standards: `{REF_DISPLAY_STANDARDS}`",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: spectrum analyzer uses high-resolution FFT, interpolated bins, and smooth curves.")
    open(os.path.join(out_dir, "UI-SPECTRUM.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 6. UI-WAVEFORM (clean kick waveform & oscilloscope)
def audit_ui_waveform(out_dir, source_dir=None, pictures=None, mode="auto", accepted=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    wave_files = []
    osc_files = []

    for rel, _, _, code_lines, stripped in files:
        is_wave = bool(re.search(r"\b(paintWave\w*|kWaveCap|waveWritePos|waveRing|Oscilloscope|WaveDeck|WaveScope|inWave|outWave)\b", stripped))
        if not is_wave:
            continue
        wave_files.append(rel)
        is_osc = mode == "oscilloscope" or bool(re.search(r"(Oscilloscope|WaveScope|1 Bar|audioScope|Trigger)", rel + "\n" + stripped, re.I))
        if is_osc:
            osc_files.append(rel)

        # 1) Tiny ring buffer capacity (< 1024 points ruins transient / kick cycle shapes)
        for m in re.finditer(r"\b(?:kWaveCap|waveCap|kScopeCap)\s*=\s*(\d+)", stripped):
            cap = int(m.group(1))
            if cap < 1024:
                ln = stripped[:m.start()].count("\n") + 1
                issues.append({
                    "kind": "tiny-wave-buffer",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: Waveform ring capacity `{m.group(0)}` (< 1024 points) is far too coarse to draw clean kick transients "
                        f"or zoomed waveform cycles. Store a high-res sample buffer (`>= 16384` samples, ideally `>= 131072` for 1-Bar sync) "
                        f"and test against `{REF_KICK_WAV}` / `{REF_KICK_LOOP_WAV}`."
                    ),
                })

        # 2) Straight polygon waveform strokes without curved joins or min/max envelope
        if re.search(r"(inPath|outPath|wavePath|scopePath)\s*\.\s*lineTo", stripped):
            has_cubic_or_envelope = bool(re.search(r"(cubicTo|quadraticTo|topPath|minPath|peakLo|peakHi)", stripped))
            for ln, line in enumerate(code_lines, 1):
                if re.search(r"strokePath\s*\(\s*(?:inPath|outPath|wavePath|scopePath)\b", line):
                    if "curved" not in line and not has_cubic_or_envelope:
                        issues.append({
                            "kind": "jagged-waveform-stroke",
                            "severity": "error",
                            "file": rel,
                            "line": ln,
                            "msg": (
                                f"{rel}:{ln}: Waveform path stroked with straight uncurved segments (`PathStrokeType` without `curved`/`rounded` "
                                "and no cubic/min-max peak envelope). Use smooth anti-aliased `PathStrokeType::curved, PathStrokeType::rounded` "
                                "with cubic/Catmull-Rom cycle interpolation (or per-pixel min/max envelopes when zoomed out) like `waveform-good-kick04-*.png`."
                            ),
                        })

        # 3) Dedicated oscilloscope mode: require timebase sync divisions + zero line / trigger
        if re.search(r"(Oscilloscope|WaveScope)", os.path.basename(rel), re.I) or mode == "oscilloscope":
            has_divisions = bool(re.search(r"(1 Bar|1/2|1/4|1/8|timebase|beat)", stripped, re.I))
            has_trigger = bool(re.search(r"(Sync|Trigger|zeroCross|MIDI|Audio)", stripped, re.I))
            if not has_divisions:
                issues.append({
                    "kind": "oscilloscope-missing-timebase",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": f"{rel}: Oscilloscope lacks tempo/timebase divisions (`1 Bar`, `1/2`, `1/4`, `1/8`) matching standard clean kick inspection.",
                })
            if not has_trigger:
                issues.append({
                    "kind": "oscilloscope-missing-trigger",
                    "severity": "error",
                    "file": rel,
                    "line": 1,
                    "msg": f"{rel}: Oscilloscope lacks trigger / sync mode (`Sync`, `MIDI`, `Audio`) so transients cannot lock stably in view.",
                })

        # 4) Bipolar cycle waveform standards (skip scrolling level/GR meters like BassControl)
        is_scroll_meter = bool(re.search(r"(BassControl|scrolling\s+low-end|level\s+meter|gr\s+meter|scopeHop)", rel + "\n" + stripped, re.I))
        if not is_scroll_meter:
            # Flag symmetric ±std::abs / ±fabsf blob rendering instead of signed bipolar cycles
            has_signed_sample = bool(re.search(r"(minSample|maxSample|peakLo|peakHi|sMin|sMax|\bneg\b|\bpos\b|sample\s*\*\s*halfH|midY\s*-\s*val|midY\s*-\s*s\b)", stripped))
            abs_blob_m = re.search(
                r"(?:midY|cy|centerY|halfH)\s*[-+]\s*(?:std::abs|fabsf?|abs)\s*\([^)]*(?:sample|wave|sig|in\[|out\[|buf\[|peak)",
                stripped,
            )
            if abs_blob_m and not has_signed_sample:
                ln = stripped[:abs_blob_m.start()].count("\n") + 1
                issues.append({
                    "kind": "symmetric-abs-blob-waveform",
                    "severity": "error",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: Waveform plots mirrored `±abs(sample)` blob envelope instead of true signed "
                        f"bipolar cycles (+v / -v around zero line). Follow `{os.path.basename(REF_WAVEFORM_LEFT_CYCLE)}` "
                        "so kick pitch cycles and phase remain readable."
                    ),
                })

            # Flag hardcoded over-zoomed multi-second waveform windows (>= 4 s) with no zoom/timebase controls
            has_zoom_ctrl = bool(re.search(r"(1/8|1/4|1/2|1\s*Bar|timebase|zoom|beatsPer)", stripped, re.I))
            wide_sec_m = re.search(r"\b(?:windowSeconds|scopeSeconds|displaySeconds|historySeconds)\s*=\s*([4-9](?:\.\d+)?|\d{2,}(?:\.\d+)?)\b", stripped)
            if wide_sec_m and not has_zoom_ctrl:
                ln = stripped[:wide_sec_m.start()].count("\n") + 1
                issues.append({
                    "kind": "overzoomed-blob-timebase",
                    "severity": "warn",
                    "file": rel,
                    "line": ln,
                    "msg": (
                        f"{rel}:{ln}: Waveform window hardcoded to `{wide_sec_m.group(0)} s` with no zoom/timebase "
                        "selector (`1/8`, `1/4`, `1/2`, `1 Bar`), producing squeezed blob silhouettes instead of "
                        f"inspectable kick cycles (ref: `{os.path.basename(REF_WAVEFORM_LEFT_CYCLE)}`)."
                    ),
                })

    scroll_files, scroll_issues = _audit_scrolling_scopes(files)
    for sf in scroll_files:
        if sf not in wave_files:
            wave_files.append(sf)
    issues.extend(scroll_issues)

    pics = _expand_pictures(pictures)
    for p in pics:
        sky_hits = _detect_skyscraper_blocks(p, max_chroma=140)
        if sky_hits:
            top_hit = sky_hits[0]
            issues.append({
                "kind": "blocky-scope-screenshot",
                "severity": "error",
                "file": os.path.basename(p),
                "line": 0,
                "msg": (
                    f"{os.path.basename(p)}: Blocky stacked bars or flat-top stair-step plateaus detected in scope screenshot "
                    f"({len(sky_hits)} block(s), top y={top_hit[0]} w={top_hit[2]}px). Smooth the envelope (>= 25 ms peak-hold/smoothing) "
                    "and draw cubic/filled ribbon paths."
                ),
            })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    note = f"{len(wave_files)} waveform file(s) ({len(osc_files)} oscilloscope)"
    if scroll_files:
        note += f", {len(scroll_files)} scrolling scope file(s)"
    if pics:
        note += f", {len(pics)} picture(s)"
    res = {
        "check": "ui-waveform",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
        "waveform_files": wave_files,
        "scrolling_scope_files": scroll_files,
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "summary_note": note,
        "reference_kick_wav": REF_KICK_WAV,
        "reference_kick_loop_wav": REF_KICK_LOOP_WAV,
        "reference_standards": REF_DISPLAY_STANDARDS,
        "reference_waveform_left_cycle": REF_WAVEFORM_LEFT_CYCLE,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-waveform.json"), "w"), indent=2)
    lines = [
        f"# UI Waveform / Kick Scope Audit: {'PASS' if clean else 'FAIL'}",
        f"Checked {note}. {len(errs)} errors, {len(warns)} warnings.",
        f"Reference Kick Stimulus: `{REF_KICK_WAV}` (`120 BPM loop`: `{REF_KICK_LOOP_WAV}`)",
        f"Visual References (`1 Bar`, `1/2`, `1/4`, `1/8`): `{REF_DISPLAY_STANDARDS}`",
        f"Bipolar Cycle Standard (left ref): `{REF_WAVEFORM_LEFT_CYCLE}`",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: waveform buffers and curve strokes support crisp transient/cycle display.")
    open(os.path.join(out_dir, "UI-WAVEFORM.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 7. UI-PRESETS-STANDARD (MBS Gold Standard + 2026-12-12 Preset Save UX)
def audit_ui_presets_standard(out_dir, source_dir=None, require_section_presets=None, require_folder_picker=None, accepted=None):
    """Verify full Master Bus Sauce preset bar, Preset Save UX standard, and section/tab preset workflow."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    if not files:
        res = {"check": "ui-presets-standard", "files_scanned": 0, "errors": 0, "warnings": 0, "pass": True, "issues": []}
        json.dump(res, open(os.path.join(out_dir, "ui-presets-standard.json"), "w"), indent=2)
        open(os.path.join(out_dir, "UI-PRESETS-STANDARD.md"), "w").write("# UI Presets Standard Audit: PASS (no source given)\n")
        return res

    # Focus on non-test / non-reference files
    prod_files = [
        (rel, full, raw, lines, stripped)
        for rel, full, raw, lines, stripped in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor)", rel)
    ]
    top_prod_files = [
        item for item in prod_files
        if not re.search(r"(^03-sections/|^06-shared/)", item[0])
    ]
    prod_code = "\n".join(stripped for _, _, _, _, stripped in prod_files)

    checks = [
        ("presets-missing-user-save", r"Save Preset|Save As|saveNameBox|askSavePreset|askName|showName\s*\(|openWithFolder|SavePresetDialog|PresetSaveDialog", "Top preset bar must support **Save Preset / Save Preset As...** to user files via an in-plugin dialog (not read-only factory list or native OS sheet)."),
        ("presets-missing-user-default", r"User Default|Save Current As Default|Save as default|userDefault|saveAsDefault|saveTabDefault", "Top preset bar must support **Save Current As Default / Load User Default / Clear User Default**."),
        ("presets-missing-clipboard", r"(Copy Preset|Paste Preset|SystemClipboard::copyTextToClipboard)", "Top preset bar must support **Copy Preset / Paste Preset** via clipboard."),
        ("presets-missing-folder-delete", r"(Show Preset Folder|Open Preset Folder|Open user presets folder|revealToUser)", "Top preset bar must include **Show/Open Preset Folder** (and Delete Preset for user presets)."),
        ("presets-missing-init-step", r"(\bInit\b|loadInit|startFresh)", "Top preset bar must provide an **Init (clean start)** option plus `<` / `>` prev/next preset stepping."),
    ]
    for kind, rx, desc in checks:
        if not re.search(rx, prod_code, re.I):
            issues.append({
                "kind": kind,
                "severity": "error",
                "file": "",
                "line": 0,
                "msg": f"{desc} (Gold standard: Master Bus Sauce `RailEditor.inc:500–581`, CSP `1.8.4.1`, EC `1.8.8.5`).",
            })

    # Pillar 1: Always open themed in-plugin Save Preset dialog (NameBox), no native OS save sheets, no silent overwrites
    if not re.search(r"(NameBox|saveNameBox|askSavePreset|askName|showName\s*\(|openWithFolder|SavePresetDialog|PresetSaveDialog)", prod_code):
        extra = " (`FileBrowserComponent::saveMode` found instead)" if re.search(r"FileBrowserComponent::saveMode", prod_code) else ""
        issues.append({
            "kind": "presets-missing-in-window-save-dialog",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": f"All preset naming, folder picking, and Replace confirmation must open inside an in-plugin themed `Save Preset` (`NameBox`) dialog — never native OS `FileChooser` save sheets{extra}.",
        })

    for rel, _, _, _, stripped in top_prod_files:
        if re.search(r"(HeaderBar|SleekHeader|PresetBar|TopBar)", rel, re.I):
            for lno, ln in enumerate(stripped.splitlines(), 1):
                if "FileBrowserComponent::saveMode" in ln:
                    issues.append({
                        "kind": "presets-native-save-dialog",
                        "severity": "error",
                        "file": rel,
                        "line": lno,
                        "msg": f"`{rel}:{lno}` top header save bar opens a native OS `FileChooser::saveMode` sheet instead of an in-plugin themed `NameBox` Save Preset dialog.",
                    })
                    break

    silent_rx_1 = re.compile(r"if\s*\(\s*!\s*asNew\b[^;{]{0,120}(existsAsFile|isNotEmpty)\s*\(\s*\)\s*\)\s*\{?[^{};]{0,180}(savePreset|writePreset|replaceWithData|writeTo)")
    silent_rx_2 = re.compile(r"command\s*==\s*2[^;{]{0,120}currentPresetFile\.existsAsFile\s*\(\s*\)[^;{]{0,120}(writePreset|savePreset|writeTo)")
    for rel, _, _, _, stripped in top_prod_files:
        if re.search(r"(SleekHeader|HeaderBar|RailEditor|PresetBar|TopBar)", rel, re.I):
            m_silent = silent_rx_1.search(stripped) or silent_rx_2.search(stripped)
            if m_silent:
                lno = stripped[:m_silent.start()].count("\n") + 1
                issues.append({
                    "kind": "presets-silent-overwrite",
                    "severity": "error",
                    "file": rel,
                    "line": lno,
                    "msg": f"`{rel}:{lno}` silently overwrites an active preset without opening the dialog — every Save click must open the pre-filled themed `Save Preset` dialog.",
                })

    # Pillar 2: Two-tier Factory/User menu, pre-filled Folder picker, and explicit Replace guard
    has_factory_tier = bool(re.search(r'("Factory presets"|"Factory"|factoryPresetFolder|N::dir\s*\(\s*"Factory")', prod_code))
    has_user_tier = bool(re.search(r'("User presets"|"User"|userPresetFolder|N::dir\s*\(\s*"User")', prod_code))
    if not (has_factory_tier and has_user_tier):
        issues.append({
            "kind": "presets-missing-factory-user-tiers",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": f"Top preset menu must expose distinct **Factory** ({has_factory_tier}) and **User** ({has_user_tier}) tiers/submenus.",
        })

    has_dup_check = bool(re.search(r"(existsAsFile|isNameTaken|replacing\s*\(|existsFolder|existsFn)", prod_code))
    has_replace_lbl = bool(re.search(r"\bReplace\b", prod_code, re.I))
    has_replace_warn = bool(re.search(r"(writes over it|replaces it|already exists|already saved|overwrite)", prod_code, re.I))
    if not (has_dup_check and has_replace_lbl and has_replace_warn):
        issues.append({
            "kind": "presets-missing-replace-guard",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": (
                f"Save Preset dialog must pre-fill active name/folder and guard overwrites with an explicit warning + **Replace** button label "
                f"(dup_check={has_dup_check}, replace_label={has_replace_lbl}, overwrite_warning={has_replace_warn})."
            ),
        })

    has_folder_picker = bool(re.search(r"(openWithFolder|folderMode|\+\s*New Folder|<none>|listUserFolders|newFolderEditor)", prod_code))
    if not has_folder_picker:
        has_user_subfolders = bool(re.search(r"(userPresetFolder|listUserFolders|openWithFolder)", prod_code))
        sev = "error" if (require_folder_picker is True or has_user_subfolders) else "warning"
        issues.append({
            "kind": "presets-missing-folder-picker",
            "severity": sev,
            "file": "",
            "line": 0,
            "msg": (
                "Save Preset dialog lacks a themed **Folder** selector (`<none>`, existing subfolders, `+ New Folder...`) "
                "using anchored `MenuFeel` popup positioning (`withTargetScreenArea`)."
            ),
        })

    # Pillar 3: Visual SAVED confirmation flash (~1.4 s) + checked write return values
    has_flash_trig = bool(re.search(r"(flashSaved|isSavedFlashActive|savedFlashUntil|savedBanner|savedFeedback)", prod_code))
    has_saved_lit = bool(re.search(r'"SAVED"', prod_code))
    if not (has_flash_trig and has_saved_lit):
        issues.append({
            "kind": "presets-missing-saved-flash",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": (
                f"Header must flash visible **`\"SAVED\"`** confirmation (~1.4 s) after every successful save/replace "
                f"(flash_timer={has_flash_trig}, saved_literal={has_saved_lit})."
            ),
        })

    write_call_rx = re.compile(r"\b(savePreset|writePreset|replaceWithData|writeTo)\s*\(")
    checked_write_rx = re.compile(r"(\bif\s*\(|\bbool\s+\w+\s*=|\bconst\s+bool\s+\w+\s*=|\bauto\s+\w+\s*=|\?|&&|\|\||return\s+(false|true)\b)")
    for rel, _, _, _, stripped in top_prod_files:
        s_lines = stripped.splitlines()
        for idx, line in enumerate(s_lines):
            pos = line.find("flashSaved")
            if pos < 0 or re.search(r"\b(void|bool)\s+([A-Za-z_]\w*::)?flashSaved\s*\(", line):
                continue
            if not re.search(r"\bflashSaved\s*\(", line):
                continue
            prev_non_empty = [ln for ln in s_lines[max(0, idx - 4):idx] if ln.strip()][-3:]
            pre_on_line = line[:pos]
            combined = "\n".join(prev_non_empty + [pre_on_line])
            if write_call_rx.search(combined) and not checked_write_rx.search(combined):
                issues.append({
                    "kind": "presets-unchecked-save-write",
                    "severity": "error",
                    "file": rel,
                    "line": idx + 1,
                    "msg": f"`{rel}:{idx + 1}` calls `flashSaved()` after an unchecked save write — inspect disk write return value before flashing confirmation.",
                })
                break

    # Pillar 4: Processor-level state persistence & tab-switch hygiene
    proc_files = [
        (rel, stripped)
        for rel, _, _, _, stripped in top_prod_files
        if re.search(r"(^|/)(PluginProcessor|Processor|Plugin)\.(h|hpp|cpp|inc)$", rel, re.I)
        or re.search(r"\bpublic\s+(juce::)?AudioProcessor\b", stripped)
    ]
    preset_state_rx = re.compile(r"\b(currentPresetFile|currentPresetName|currentPresetKey|sleekPresetName|activePresetFile|activePresetName|loadedPresetFile)\b")
    if proc_files:
        proc_code = "\n".join(s for _, s in proc_files)
        if not preset_state_rx.search(proc_code):
            issues.append({
                "kind": "presets-state-not-on-processor",
                "severity": "error",
                "file": proc_files[0][0],
                "line": 1,
                "msg": "Active preset tracking (`currentPresetFile`, `currentPresetName`, `currentPresetKey`) must live on the **Processor**, not only on the Editor component, so closing/reopening the DAW window keeps the loaded preset state.",
            })

    if re.search(r"\bcurrentPresetFile\b", prod_code):
        reset_name_rx = re.compile(r"\b(sleekPresetName|currentPresetName|activePresetName)\s*(\.\s*clear\s*\(\s*\)|=\s*(\"\"|juce::String\s*\(\s*\)|startName\s*\())")
        decl_name_rx = re.compile(r"\b(juce::)?String\s+(sleekPresetName|currentPresetName|activePresetName)\b")
        clear_file_rx = re.compile(r"\bcurrentPresetFile\s*=\s*(juce::File\s*(\(\s*\)|\{\s*\})|\{\s*\})")
        for rel, _, _, _, stripped in top_prod_files:
            s_lines = stripped.splitlines()
            for idx, line in enumerate(s_lines):
                if reset_name_rx.search(line) and not decl_name_rx.search(line):
                    win = "\n".join(s_lines[max(0, idx - 3):min(len(s_lines), idx + 4)])
                    if not clear_file_rx.search(win):
                        issues.append({
                            "kind": "presets-stale-file-on-reset",
                            "severity": "error",
                            "file": rel,
                            "line": idx + 1,
                            "msg": f"`{rel}:{idx + 1}` resets active preset name without clearing `currentPresetFile`, risking saving onto a previous tab/preset's file.",
                        })
                        break

    # Detect multi-section / tabbed DSP plugins (e.g. Compressor + SidechainDrawer/EQ, or 2+ 03-sections/* dirs)
    sec_dirs = {
        rel.split("/")[1]
        for rel, _, _, _, _ in files
        if rel.startswith("03-sections/") and len(rel.split("/")) >= 2
    }
    has_sub_drawer_or_tabs = bool(re.search(r"(SidechainDrawer|Drawer|eqPresetMenu|sectionAction|SectionPreset|Tab)", prod_code))
    multi_section = bool(require_section_presets) if require_section_presets is not None else (len(sec_dirs) >= 2 or has_sub_drawer_or_tabs)
    if multi_section:
        has_sec_presets = bool(re.search(
            r"(sectionAction|eqPresetMenu|SectionPreset|sectionPreset|\.mbssection|Save .* settings|Load .* settings|Save EQ|Copy .* settings)",
            prod_code,
            re.I,
        ))
        if not has_sec_presets:
            issues.append({
                "kind": "presets-missing-section-presets",
                "severity": "error",
                "file": "",
                "line": 0,
                "msg": (
                    "Multi-section / tabbed plugin does not expose per-section / per-tab presets "
                    "(Save / Load / Copy / Paste / Start settings for individual sections or tabs, like Master Bus Sauce `RailEditor.inc:638–736`)."
                ),
            })

    # Advisory (2026-12-17, Dane: "Folder carries section"): new presets put section in folder (<Category>/<SECTION>/<name>),
    # while legacy "SECTION - name" files remain readable.
    sec_prefix_rx = re.compile(r'(sectionName|sectionPrefix|section)\s*\+\s*"\s*-\s*"[^;\n]{0,120}(savePreset|writePreset|getChildFile)', re.I)
    for rel, _, _, _, stripped in top_prod_files:
        m_sp = sec_prefix_rx.search(stripped)
        if m_sp:
            lno = stripped[:m_sp.start()].count("\n") + 1
            issues.append({
                "kind": "presets-section-prefix-in-name",
                "severity": "warning",
                "file": rel,
                "line": lno,
                "msg": (
                    f"`{rel}:{lno}` builds preset names with `\"SECTION - \"` prefix. Dane's 2026-12-17 convention uses "
                    "`<Category>/<SECTION>/<name>` (Folder carries section) for new saves while keeping legacy `SECTION - name` files readable."
                ),
            })
            break

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warning"]
    clean = len(errs) == 0
    res = {
        "check": "ui-presets-standard",
        "files_scanned": len(files),
        "multi_section_detected": multi_section,
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-presets-standard.json"), "w"), indent=2)
    lines = [
        f"# UI Presets Standard Audit (MBS + Save UX Benchmark): {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} files (multi-section/tabbed: {multi_section}). {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        tag = "[WARNING]" if iss["severity"] == "warning" else "[ERROR]"
        lines.append(f"- **{tag}** `{iss['kind']}`: {iss['msg']}")
    if not kept:
        lines.append("- Clean: Factory + User tiers, in-window Save Preset dialog (NameBox + Folder picker + Replace guard), `SAVED` confirmation flash with checked writes, Processor state persistence, tab-reset hygiene, User Default, Copy/Paste, Init, Folder/Delete, and Section/Tab presets verified.")
    open(os.path.join(out_dir, "UI-PRESETS-STANDARD.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 8. UI-CHROME-STANDARD (Gear, Version, Hover Help, GUI Size 50%)
def audit_ui_chrome_standard(out_dir, source_dir=None, accepted=None, release=False):
    """Verify Dane Audio chrome standard: Gear menu (Version, 50% GUI size) and 4-Part Help System.

    4-Part Help System (inside Gear -> Help):
      1. Hover Help toggle + TooltipWindow + setTooltip(...) — always error if missing.
      2. Section Hints toggle (brief inline descriptions, OFF by default) — warn in dev, error with release=True.
      3. Interactive Guided Tour (section-by-section Back/Next/Skip/Done) — warn in dev, error with release=True.
      4. In-Plugin Searchable Manual (section list + live search bar) — warn in dev, error with release=True.
    """
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    if not files:
        res = {"check": "ui-chrome-standard", "files_scanned": 0, "release_mode": bool(release), "errors": 0, "warnings": 0, "pass": True, "issues": []}
        json.dump(res, open(os.path.join(out_dir, "ui-chrome-standard.json"), "w"), indent=2)
        open(os.path.join(out_dir, "UI-CHROME-STANDARD.md"), "w").write("# UI Chrome Standard Audit: PASS (no source given)\n")
        return res

    prod_code = "\n".join(
        stripped for rel, _, _, _, stripped in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor)", rel)
    )

    if not re.search(r"(gearMenu|header::gear|gearButton|Gear|settingsButton|openSettings)", prod_code, re.I):
        issues.append({
            "kind": "chrome-missing-gear-menu",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": (
                "Header lacks a **Gear / Settings menu** exposing Version, Hover Help toggle, GUI Size scale selector (including `50%`), "
                "and preset folder shortcut (Gold standard: Master Bus Sauce `RailEditor.inc:748–765`)."
            ),
        })

    if not re.search(r"(JucePlugin_VersionString|kVersion|VersionString)", prod_code):
        issues.append({
            "kind": "chrome-missing-version",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": "Plugin version (`JucePlugin_VersionString`) is not surfaced cleanly in the gear/settings menu or About box.",
        })

    has_tooltip_inst = bool(re.search(r"std::make_unique\s*<\s*juce::TooltipWindow|juce::TooltipWindow\s+[A-Za-z_]|TooltipWindow\s*>", prod_code))
    has_set_tooltip = bool(re.search(r"\bsetTooltip\s*\(", prod_code))
    has_help_toggle = bool(re.search(r"(helpMode|HELP:|Hover Help|Help\s*\(|tooltipWindow)", prod_code))
    if not (has_tooltip_inst and has_set_tooltip and has_help_toggle):
        issues.append({
            "kind": "chrome-missing-hover-help",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": (
                f"Hover help incomplete (TooltipWindow instance={has_tooltip_inst}, setTooltip() calls={has_set_tooltip}, "
                f"hover-help toggle/chip={has_help_toggle}). Instantiate `juce::TooltipWindow` in the editor, add `setTooltip(...)` across controls, "
                "and expose hover help in the gear menu / header."
            ),
        })

    has_50pct_choice = bool(
        re.search(r"50\s*%", prod_code)
        or (re.search(r"(Window size|GUI [Ss]ize|Scale)", prod_code, re.I) and re.search(r"\{\s*50\b", prod_code))
    )
    if not has_50pct_choice:
        issues.append({
            "kind": "chrome-missing-50pct-size-menu",
            "severity": "error",
            "file": "",
            "line": 0,
            "msg": (
                "Gear / Settings menu does not offer a **GUI Size** selector going down to **50%** (`50 %`, `75 %`, `100 %`, `125 %`, `150 %`) "
                "alongside bottom-right corner dragging."
            ),
        })

    tier_sev = "error" if release else "warn"

    # Part 2: Section Hints toggle (inline descriptions next to sections/labels, OFF by default)
    has_section_hints = bool(
        re.search(r'(sectionHints|showHints|inlineHints|hintsMode|helpHints|showDescriptions|"Section Hints"|"Show Hints"|"Inline Help")', prod_code, re.I)
    )
    if not has_section_hints:
        issues.append({
            "kind": "chrome-missing-section-hints",
            "severity": tier_sev,
            "file": "",
            "line": 0,
            "msg": (
                "4-Part Help (#2 Section Hints) missing: add a toggleable **Section Hints** option under `Gear -> Help` "
                "(starts OFF to keep the UI clean; shows brief inline descriptions next to section headers/labels when turned ON). "
                + ("(BLOCKED in `--release` mode.)" if release else "(Reminder in dev mode — required with `--release`.)")
            ),
        })

    # Part 3: Interactive Guided Tour (section-by-section spotlight walkthrough with Back / Next / Skip / Done)
    has_tour_sym = bool(
        re.search(r'(guidedTour|interactiveTour|helpGuide|tourOverlay|Walkthrough|TourStep|launchTour|startTour|"Guided Tour"|"Interactive Tour"|"Help Guide")', prod_code, re.I)
    )
    has_tour_nav = bool(re.search(r"\b(Skip|Next)\b", prod_code) and re.search(r"\b(Back|Prev|Done|Finish)\b", prod_code))
    has_interactive_tour = has_tour_sym and has_tour_nav
    if not has_interactive_tour:
        issues.append({
            "kind": "chrome-missing-interactive-tour",
            "severity": tier_sev,
            "file": "",
            "line": 0,
            "msg": (
                f"4-Part Help (#3 Interactive Guided Tour) incomplete (tour_component={has_tour_sym}, nav_controls={has_tour_nav}): "
                "add a launchable section-by-section walkthrough under `Gear -> Help` with **Back / Next / Skip / Done** controls. "
                + ("(BLOCKED in `--release` mode.)" if release else "(Reminder in dev mode — required with `--release`.)")
            ),
        })

    # Part 4: In-Plugin Searchable Manual (themed overlay with section list + search bar)
    has_manual_ui = bool(
        re.search(r'(manualOverlay|openManual|showManual|pluginManual|ManualView|ManualPanel|"Manual"|"User Manual")', prod_code, re.I)
    )
    has_manual_search = bool(re.search(r"(searchBox|searchEditor|manualSearch|filterManual|TextEditor|searchInput)", prod_code, re.I))
    has_searchable_manual = has_manual_ui and has_manual_search
    if not has_searchable_manual:
        issues.append({
            "kind": "chrome-missing-searchable-manual",
            "severity": tier_sev,
            "file": "",
            "line": 0,
            "msg": (
                f"4-Part Help (#4 In-Plugin Searchable Manual) incomplete (manual_overlay={has_manual_ui}, search_bar={has_manual_search}): "
                "add a themed in-plugin manual overlay under `Gear -> Help` with a clickable section list + live search bar (PDF export optional). "
                + ("(BLOCKED in `--release` mode.)" if release else "(Reminder in dev mode — required with `--release`.)")
            ),
        })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    res = {
        "check": "ui-chrome-standard",
        "files_scanned": len(files),
        "release_mode": bool(release),
        "help_tiers": {
            "hover_help": bool(has_tooltip_inst and has_set_tooltip and has_help_toggle),
            "section_hints": has_section_hints,
            "interactive_tour": has_interactive_tour,
            "searchable_manual": has_searchable_manual,
        },
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-chrome-standard.json"), "w"), indent=2)
    lines = [
        f"# UI Chrome Standard Audit (Gear / Version / 4-Part Help / Size): {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} files (release_mode={bool(release)}). {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: Gear menu, visible version, full 4-Part Help System (Hover Help, Section Hints, Interactive Tour, Searchable Manual), and 50%-150% GUI size selector verified.")
    open(os.path.join(out_dir, "UI-CHROME-STANDARD.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ui_presets_standard(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-presets-standard")
    ap.add_argument("--source")
    ap.add_argument("--require-section-presets", action="store_true", default=None)
    ap.add_argument("--require-folder-picker", action="store_true", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_presets_standard(
        a.out,
        source_dir=a.source,
        require_section_presets=a.require_section_presets,
        require_folder_picker=a.require_folder_picker,
    )
    print(f"[ui-presets-standard] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res.get('warnings', 0)} warn) -> {a.out}/UI-PRESETS-STANDARD.md")
    return 0 if res["pass"] else 1


def main_ui_chrome_standard(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-chrome-standard")
    ap.add_argument("--source")
    ap.add_argument("--release", action="store_true", help="Treat missing 4-Part Help items (#2 Section Hints, #3 Interactive Tour, #4 Searchable Manual) as hard errors")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_chrome_standard(a.out, source_dir=a.source, release=a.release)
    print(f"[ui-chrome-standard] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-CHROME-STANDARD.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ CLI entrypoints
def main_ui_resize(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-resize")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_resize(a.out, source_dir=a.source, pictures=a.pictures)
    print(f"[ui-resize] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-RESIZE.md")
    return 0 if res["pass"] else 1


def main_ui_popups(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-popups")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_popups(a.out, source_dir=a.source, pictures=a.pictures)
    print(f"[ui-popups] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-POPUPS.md")
    return 0 if res["pass"] else 1


def main_eq_filter(argv):
    ap = argparse.ArgumentParser(prog="aim-bench eq-filter-behavior")
    ap.add_argument("--source")
    ap.add_argument("--bundle")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--require-eq", action="store_true")
    ap.add_argument("--emulation-curve-override", action="store_true", help="Allow non-Pro-Q curve thickness when explicitly emulating another device")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_eq_filter_behavior(a.out, source_dir=a.source, bundle=a.bundle, require_eq=a.require_eq, pictures=a.pictures, emulation_curve_override=a.emulation_curve_override)
    print(f"[eq-filter-behavior] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/EQ-FILTER-BEHAVIOR.md")
    return 0 if res["pass"] else 1


def main_brand_hygiene(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-brand-hygiene")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--product", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_brand_hygiene(a.out, source_dir=a.source, pictures=a.pictures, product=a.product)
    print(f"[ui-brand-hygiene] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['needs_approval']} needs approval) -> {a.out}/UI-BRAND-HYGIENE.md")
    return 0 if res["pass"] else 1


def main_ui_spectrum(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-spectrum")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_spectrum(a.out, source_dir=a.source, pictures=a.pictures)
    print(f"[ui-spectrum] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-SPECTRUM.md")
    return 0 if res["pass"] else 1


def main_ui_waveform(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-waveform")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--mode", default="auto", choices=["auto", "oscilloscope"])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_waveform(a.out, source_dir=a.source, pictures=a.pictures, mode=a.mode)
    print(f"[ui-waveform] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-WAVEFORM.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ 9. UI-VALUE-FORMATTING (2026-12-17)
_SEMVER_RX = re.compile(r"\b[vV]?\d+(?:\.\d+){2,}\b")
_PCT_DEC_RX = re.compile(r"[+-]?\d+\.(\d+)\s*%")
_DB_DEC_RX = re.compile(r"(?<![.\w])[+-]?\d+\.(\d+)\s*dB\b")
_LUFS_DEC_RX = re.compile(r"(?<![.\w])[+-]?\d+\.(\d+)\s*LUFS\b", re.I)
_TIME_FREQ_DEC_RX = re.compile(r"(?<![.\w])[+-]?(\d+)\.(\d+)\s*(ms|Hz|BPM|st)\b")
_SEC_KHZ_DEC_RX = re.compile(r"(?<![.\w])[+-]?\d+\.(\d+)\s*(kHz|:1|\bs\b)")
_RAW_FLOAT4_RX = re.compile(r"(?<![.\d])[+-]?\d+\.\d{4,}(?![.\d])")


def check_display_value_precision(text):
    """Return list of precision-rounding violations in a UI string or parameter readout."""
    if not text:
        return []
    cleaned = _SEMVER_RX.sub(" ", str(text).replace("\u2212", "-"))
    reasons = []
    seen = set()

    def add(reason):
        if reason not in seen:
            seen.add(reason)
            reasons.append(reason)

    for m in _PCT_DEC_RX.finditer(cleaned):
        if len(m.group(1)) >= 2:
            add(f"over-precise percentage `{m.group(0).strip()}` ({len(m.group(1))} decimals; max 1 allowed)")
    for m in _DB_DEC_RX.finditer(cleaned):
        if len(m.group(1)) >= 2:
            add(f"over-precise decibel readout `{m.group(0).strip()}` ({len(m.group(1))} decimals; max 1 allowed)")
    for m in _LUFS_DEC_RX.finditer(cleaned):
        if len(m.group(1)) >= 2:
            add(f"over-precise LUFS readout `{m.group(0).strip()}` ({len(m.group(1))} decimals; max 1 allowed)")
    for m in _TIME_FREQ_DEC_RX.finditer(cleaned):
        whole, frac = m.group(1), m.group(2)
        if len(frac) >= 3 or (int(whole) >= 10 and len(frac) >= 2):
            add(f"over-precise {m.group(3)} readout `{m.group(0).strip()}` ({len(frac)} decimals)")
    for m in _SEC_KHZ_DEC_RX.finditer(cleaned):
        if len(m.group(1)) >= 3:
            add(f"over-precise {m.group(2)} readout `{m.group(0).strip()}` ({len(m.group(1))} decimals; max 2 allowed)")
    for m in _RAW_FLOAT4_RX.finditer(cleaned):
        add(f"unrounded raw float `{m.group(0).strip()}` (4+ decimal places)")
    # 2026-12-17 Dane approved (number-standards report, 73 plug-ins / ~25 companies): about 3 digits - small numbers keep
    # decimals, big ones drop them (0.10 ms, 6.7 ms, 16 ms, 1.35 s, 49.6 Hz, 391 Hz, 6.0 kHz, 3.5:1, 17:1); whole % from 10 %;
    # never "minus zero".
    for m in _SIG3_RX.finditer(cleaned):
        whole, frac, unit = m.group(1), m.group(2), m.group(3)
        sig = (len(whole.lstrip("0")) + len(frac)) if whole.lstrip("0") else len(frac.lstrip("0"))
        if sig > 3:
            add(f"more than 3 digits `{m.group(0).strip()}` (keep about 3: e.g. 0.10 ms, 6.7 ms, 16 ms, 49.6 Hz, 391 Hz, 3.5:1, 17:1)")
    for m in _PCT_BIG_DEC_RX.finditer(cleaned):
        add(f"percent from 10 % shows a decimal `{m.group(0).strip()}` (whole numbers: 60 %, 7 %)")
    for m in _NEG_ZERO_RX.finditer(cleaned):
        add(f"minus zero `{m.group(0).strip()}` (write 0)")
    return reasons


_SIG3_RX = re.compile(r"(?<![.\w])[+-]?(\d+)\.(\d+)\s*(ms|s|sec|Hz|kHz|:1|k)\b")
_PCT_BIG_DEC_RX = re.compile(r"(?<![.\w])[+-]?[1-9]\d+\.\d+\s*%")
_NEG_ZERO_RX = re.compile(r"(?<![\w./])-0(?:\.0+)?(?![.\d])(?:\s*(?:dB|LUFS|%|ms|Hz))?")
_UNIT_WORD_RX = re.compile(r"\b(ratio|attack|release|thresh\w*|gain|output|input|freq\w*|cutoff|decay|pre-?delay|delay|time|mix|ceiling|ms|hz|db|lufs)\b", re.I)   # KNEE, AMOUNT, DRIVE, DEPTH can be plain scales   # words that always carry a unit; AMOUNT / DRIVE / DEPTH can be plain scales
_GAIN_NAME_RX = re.compile(r"(gain|output|input|boost|level|trim|make-?up|volume|drive|\bout\b)", re.I)
_DELAY_NAME_RX = re.compile(r"(delay|echo|pre-?delay|predelay|offset|tap)", re.I)
_FREQ_NAME_RX = re.compile(r"(freq\w*|cutoff|crossover|hi-?pass|lo-?pass|hpf|lpf)", re.I)
_NOTE_DIV_RX = re.compile(r"^(?:\d+\s*/\s*\d+[DT]?|\d+\s*(?:BAR|BARS))$", re.I)


def is_musical_note_scale(scale):
    """Return True when a parameter's scale uses musical note divisions (e.g. 1/64, 1/16, 1/4, 1)."""
    if not scale:
        return False
    hits = sum(1 for v in scale if _NOTE_DIV_RX.match(str(v).strip()))
    return hits >= 2


def check_param_readout(name, text, label="", scale=None):
    """2026-12-17 (Dane Hybrid Standard): a DAW parameter's readout. Adds to check_display_value_precision:
    a number carries its unit (dB, LUFS, Hz/kHz, ms/s, %, :1), ms -> s from 1000 ms (delay times may stay in ms),
    Hz -> kHz from 1000 Hz (no bare 'k' shorthand like 3.3k). Musical note-division scales (1/64..1/16..1) stay protected.
    `label` is the parameter's unit label: hosts show text + label (iZotope, SSL, AIR send "250" + "ms"), so both are read."""
    t = str(text).strip().replace("\u2212", "-")   # a typographic minus is a minus
    lab = str(label or "").strip()
    if lab and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t) and not t.lower().endswith(lab.lower()):
        t = f"{t} {lab}"
    if is_musical_note_scale(scale) and (_NOTE_DIV_RX.match(t) or re.fullmatch(r"\d+", t)):
        return []
    reasons = list(check_display_value_precision(t))
    # the control's own word is the last word of its name ("Delay Filter Poles" is POLES in the DELAY section, not a delay time)
    words = [w for w in re.split(r"[\s_/-]+", str(name or "")) if w and not re.fullmatch(r"\d+|\(.*\)|[a-z]", w, re.I)]
    last = words[-1] if words else ""
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t) and _UNIT_WORD_RX.fullmatch(last) and not re.search(r"\b(q|bandwidth|steps|voices|ratio)\b", name or "", re.I):
        reasons.append(f"number with no unit `{t}` for `{name}` (write the unit: ms, dB, LUFS, Hz, %, :1)")
    elif re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t) and re.search(r"\bratio\b", name or "", re.I):
        reasons.append(f"ratio without `:1` `{t}` (write 4:1)")
    if _FREQ_NAME_RX.search(name or ""):
        mk = re.search(r"(?<![.\w])(\d+(?:\.\d+)?)\s*k\b(?!Hz)", t, re.I)
        if mk:
            reasons.append(f"frequency shorthand `{mk.group(0).strip()}` (write {mk.group(1)} kHz)")
    mq = re.fullmatch(r"[+-]?(\d+)\.(\d+)", t)
    if mq:
        w, fr = mq.group(1), mq.group(2)
        if ((len(w.lstrip("0")) + len(fr)) if w.lstrip("0") else len(fr.lstrip("0"))) > 3:
            if re.search(r"(\bq\b|bandwidth)", name or "", re.I):
                reasons.append(f"Q with more than 3 digits `{t}` (0.71, 1.00, 9.15, 40.0)")
            else:
                reasons.append(f"plain number with more than 3 digits `{t}` (60.00 -> 60, 1.250 -> 1.25)")
    # Dane 2026-12-17 ("Show +"): a positive gain reads +6.0 dB
    mp = re.search(r"(?<![\w.+-])(\d+(?:\.\d+)?)\s*dB\b(?!\s*/)", t)
    if mp and float(mp.group(1)) > 0 and _GAIN_NAME_RX.search(name or "") and not re.search(r"(knee|range|depth|reduction|threshold|thresh)", name or "", re.I):
        reasons.append(f"positive gain without + `{t}` (write +{mp.group(1)} dB)")
    m = re.search(r"(?<![.\w])(\d{4,})(?:\.\d+)?\s*ms\b", t)
    if m and not _DELAY_NAME_RX.search(name or ""):
        reasons.append(f"ms from 1000 not in seconds `{t}` (1347 ms -> 1.35 s)")
    m = re.search(r"(?<![.\w])(\d{4,})(?:\.\d+)?\s*Hz\b", t)
    if m:
        reasons.append(f"Hz from 1000 not in kHz `{t}` (6049 Hz -> 6.0 kHz)")
    return reasons


def audit_ui_value_formatting(out_dir, source_dir=None, pictures=None, bundle=None, accepted=None, accepted_hardware_dials=None):
    """Reject unrounded floating-point UI text and parameter display values (e.g. 0.975066%, 6.94462%, -3.4829 dB)."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    prod_files = [
        item for item in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor)", item[0])
    ]

    round_guard_rx = re.compile(
        r"(roundToInt|std::round|std::lround|lrint|floor|ceil|\(int\)|static_cast<\s*int|size_t|\bint\s*\(|\bString\s*\()"
    )
    debug_line_rx = re.compile(r"\b(DBG|fprintf|printf|std::cout|std::cerr|say)\s*\(")
    raw_juce_str_rx = re.compile(
        r'juce::String\s*\(\s*([^,;"\n][^\n;]*?)\s*\)\s*\+\s*(?:juce::String\s*\(\s*)?"[^"\n]{0,12}(?:%|dB|ms|Hz|kHz|BPM|st|:1)'
    )
    raw_to_str_rx = re.compile(
        r'std::to_string\s*\(\s*([^,;\n]+?)\s*\)\s*\+\s*"[^"\n]{0,12}(?:%|dB|ms|Hz|kHz|BPM|st|:1)'
    )
    excess_juce_dec_rx = re.compile(
        r'juce::String\s*\([^,\n]+,\s*(\d+)\s*\)\s*(?:\+\s*(?:juce::String\s*\(\s*)?"[^"\n]{0,12}(%|dB|ms|Hz|kHz|BPM|st|:1|\bs\b)|<<\s*"[^"\n]{0,12}(%|dB|ms|Hz|kHz|BPM|st|:1|\bs\b))'
    )
    excess_fmt_dec_rx = re.compile(
        r'(?:%|\{:?)\.(\d+)f[^"\n]{0,12}(%|dB|ms|Hz|kHz|BPM|st|:1)'
    )
    any_juce_4plus_rx = re.compile(r'juce::String\s*\([^,\n]+,\s*([4-9]|\d{2,})\s*\)')

    for rel, _, _, _, stripped in prod_files:
        for lno, line in enumerate(stripped.splitlines(), 1):
            if debug_line_rx.search(line):
                continue

            for m in raw_juce_str_rx.finditer(line):
                expr = m.group(1).strip()
                # Ignore balanced integer expressions or inner parenthesized 2-arg juce::String calls
                if "," in expr or expr.startswith('"') or round_guard_rx.search(expr):
                    continue
                issues.append({
                    "kind": "value-unrounded-juce-string",
                    "severity": "error",
                    "file": rel,
                    "line": lno,
                    "msg": (
                        f"`{rel}:{lno}` converts an unrounded float via 1-arg `juce::String({expr})` next to a display unit. "
                        "Use `juce::String(val, 0/1)` or `juce::roundToInt(val)` so UI never shows `0.975066%` / `-3.4829 dB`."
                    ),
                })

            for m in raw_to_str_rx.finditer(line):
                expr = m.group(1).strip()
                if round_guard_rx.search(expr):
                    continue
                issues.append({
                    "kind": "value-raw-to-string",
                    "severity": "error",
                    "file": rel,
                    "line": lno,
                    "msg": f"`{rel}:{lno}` uses `std::to_string({expr})` next to an audio unit without rounding.",
                })

            for m in excess_juce_dec_rx.finditer(line):
                decs = int(m.group(1))
                unit = m.group(2) or m.group(3)
                limit = 1 if unit in ("%", "dB") else 2
                if decs > limit:
                    issues.append({
                        "kind": "value-excessive-decimals",
                        "severity": "error",
                        "file": rel,
                        "line": lno,
                        "msg": f"`{rel}:{lno}` formats `{unit}` with `{decs}` decimal places (max `{limit}` allowed for `{unit}`).",
                    })

            for m in excess_fmt_dec_rx.finditer(line):
                decs = int(m.group(1))
                unit = m.group(2)
                limit = 1 if unit in ("%", "dB") else 2
                if decs > limit:
                    issues.append({
                        "kind": "value-excessive-decimals",
                        "severity": "error",
                        "file": rel,
                        "line": lno,
                        "msg": f"`{rel}:{lno}` uses `.{decs}f` format specifier for `{unit}` (max `{limit}` decimals).",
                    })

            m4 = any_juce_4plus_rx.search(line)
            if m4:
                issues.append({
                    "kind": "value-excessive-decimals",
                    "severity": "error",
                    "file": rel,
                    "line": lno,
                    "msg": f"`{rel}:{lno}` formats a UI number with `{m4.group(1)}` decimal places (`juce::String(..., {m4.group(1)})`).",
                })

    # Screenshot OCR checks
    for p in _expand_pictures(pictures):
        o = _ocr_picture(p)
        bname = os.path.basename(p)
        for t in o.get("texts", []):
            txt = (t.get("text") or "").strip()
            if not txt:
                continue
            for reason in check_display_value_precision(txt):
                issues.append({
                    "kind": "value-overprecise-ocr",
                    "severity": "error",
                    "file": bname,
                    "line": 0,
                    "msg": f"{bname}: OCR readout `{txt}` failed value-rounding check — {reason}.",
                })

    # Live plugin binary parameter display check via BenchHost
    benchhost = os.path.join(AIM_VER_DIR, "bin", "BenchHost")
    hw_rxs = [re.compile(x["match"] if isinstance(x, dict) else str(x), re.I) for x in (accepted_hardware_dials or [])]
    suppressed_hw = []
    if bundle and os.path.exists(bundle) and os.path.exists(benchhost):
        try:
            r = subprocess.run([benchhost, "list", bundle], capture_output=True, text=True, timeout=120)
            if r.returncode == 0:
                params = json.loads(r.stdout).get("parameters") or []
                for p in params:
                    nm = str(p.get("name", "")).strip()
                    sc = p.get("scale") or []
                    for val_txt in sc:
                        if hw_rxs and any(rx.search(nm) or rx.search(f"{nm}: {val_txt}") for rx in hw_rxs):
                            if nm not in suppressed_hw:
                                suppressed_hw.append(nm)
                            break
                        for reason in check_param_readout(nm, str(val_txt), p.get("label", ""), scale=sc):
                            issues.append({
                                "kind": "value-overprecise-param",
                                "severity": "error",
                                "file": os.path.basename(bundle),
                                "line": 0,
                                "msg": f"Parameter `{nm}` display text `{val_txt}` failed rounding check — {reason}.",
                            })
                            break
        except Exception:
            pass

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    clean = len(errs) == 0
    res = {
        "check": "ui-value-formatting",
        "files_scanned": len(prod_files),
        "pictures_scanned": len(_expand_pictures(pictures)),
        "errors": len(errs),
        "warnings": 0,
        "suppressed": len(suppressed),
        "suppressed_hardware_dials": suppressed_hw,
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-value-formatting.json"), "w"), indent=2)
    lines = [
        f"# UI Value Formatting Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(prod_files)} source files, {res['pictures_scanned']} pictures. {len(errs)} errors.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[ERROR]** `{iss['kind']}`: {iss['msg']}")
    if not kept:
        lines.append("- Clean: all `%`, `dB`, `ms`, `Hz`, `kHz`, `BPM`, `s`, `:1` readouts cleanly rounded.")
    else:
        lines.append("")
        lines.append("> Tip: Drop in `AIM Benchmark/0.12.0/blocks/DaneNumbers.h` (`dane::TidyFloat`) to satisfy Dane's 3-digit + unit + `+dB` rules without changing parameter IDs, ranges, or sound.")
    open(os.path.join(out_dir, "UI-VALUE-FORMATTING.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ui_value_formatting(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-value-formatting")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--bundle")
    ap.add_argument("--accepted-hardware-dial", action="append", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_value_formatting(
        a.out,
        source_dir=a.source,
        pictures=a.pictures,
        bundle=a.bundle,
        accepted_hardware_dials=a.accepted_hardware_dial,
    )
    print(f"[ui-value-formatting] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err) -> {a.out}/UI-VALUE-FORMATTING.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ 10. UI-SECTION-CONSISTENCY (2026-12-17)
def _is_move_panel_ui(rel, stripped):
    """Detect genuine MOVE / Modulation popover/panel UI implementations (excluding compact LFO pills and status string helpers)."""
    has_modes = sum(1 for tok in ("RANDOM", "PATTERN", "HUMAN", "PUSH") if re.search(rf'"{tok}"', stripped))
    if has_modes < 3:
        return False
    # Exclude compact LFO deviation pill strip {"OFF", "RANDOM", "PATTERN", "HUMAN"}
    if re.search(r'"OFF"\s*,\s*"RANDOM"\s*,\s*"PATTERN"\s*,\s*"HUMAN"', stripped) and not re.search(r'(STEPS|Draw below)', stripped):
        return False
    has_panel_controls = bool(re.search(
        r'("STEPS"|"\d+\s+STEPS"|"Draw below"|"1/4"|"1/8"|\b(?:rateNames|modRateNames)\b|\brates\s*\(\s*\))',
        stripped,
    ))
    looks_move_component = bool(re.search(r'(MoveBox|MovePanel|ModPanel|DaneMovementBox|PushMoveBox|ReverbMove|DelayMove)', rel, re.I))
    return has_panel_controls or looks_move_component


def audit_ui_section_consistency(out_dir, source_dir=None, pictures=None, accepted_deviations=None, accepted=None):
    """Verify new sections reuse existing plugin standards (especially MOVE popover triggers/rates/steps) and ask Dane before deviating."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    prod_files = [
        item for item in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor|ClickAll|Snap\.)", item[0])
    ]
    all_prod_code = "\n".join(item[4] for item in prod_files)

    # Group matching .h/.hpp/.cpp/.inc units by directory+stem (so ModPanel.h + ModPanel.cpp count as one component)
    units = {}
    unit_order = []
    for rel, _, _, _, stripped in prod_files:
        stem = os.path.splitext(rel)[0]
        if stem not in units:
            units[stem] = {"rels": [], "code": []}
            unit_order.append(stem)
        units[stem]["rels"].append(rel)
        units[stem]["code"].append(stripped)

    # Identify MOVE UI implementations in source
    move_files = []
    for stem in unit_order:
        merged_rel = units[stem]["rels"][0]
        merged_code = "\n".join(units[stem]["code"])
        if _is_move_panel_ui(merged_rel, merged_code):
            move_files.append((merged_rel, merged_code))

    rate_tokens = ("1/4", "1/8", "1/16", "1/32", "1/64", "1 BAR", "1/2", "1/1", "2/1", "4/1", "1/4D", "1/8D", "1/16D", "1/4T", "1/8T", "1/16T")
    shared_has_sync = bool(re.search(r"\b(syncNames|modSyncNames)\b", all_prod_code))
    shared_has_rates = bool(re.search(r"\b(rateNames|modRateNames|rates\s*\(\s*\))\b", all_prod_code))

    canonical_panels = []
    drifted_panels = []

    for rel, stripped in move_files:
        has_grid = bool(re.search(r'"GRID"', stripped))
        has_audio = bool(re.search(r'"AUDIO"', stripped))
        has_both = bool(re.search(r'"(?:AUDIO\s*\+\s*GRID|GRID\s*\+\s*AUDIO)"', stripped))
        uses_sync_helper = bool(re.search(r"\b(syncNames|modSyncNames)\b", stripped)) and shared_has_sync
        triggers_ok = (has_grid and has_audio and has_both) or uses_sync_helper

        rate_hits = sum(1 for rtok in rate_tokens if re.search(rf'"{re.escape(rtok)}"', stripped) or re.search(r'"1/1"', stripped))
        uses_rate_helper = bool(re.search(r"\b(rateNames|modRateNames|rates\s*\(\s*\))\b", stripped)) and shared_has_rates
        rates_ok = rate_hits >= 5 or uses_rate_helper

        has_rogue_draw_below = bool(re.search(r'"Draw below"', stripped, re.I))
        has_rogue_cycle_steps = bool(re.search(r'"\d+\s+STEPS"', stripped)) and not bool(re.search(r"addItem", stripped))

        # DepthControls-style ComboBox panels use rates() + ComboBox addItem("STEPS") without inline GRID/AUDIO buttons
        is_combobox_depth_panel = bool(re.search(r"rate\.addItemList\s*\(\s*rates\s*\(\s*\)", stripped) and re.search(r"steps\.addItem", stripped))

        reasons = []
        if has_grid and not triggers_ok:
            reasons.append("missing `AUDIO` and `AUDIO + GRID` trigger buttons (collapsed to `GRID` only)")
        if (has_grid or has_rogue_draw_below or has_rogue_cycle_steps) and not is_combobox_depth_panel and not rates_ok:
            reasons.append("collapsed rate selector instead of full direct rate pills (`1/4`..`1/64`, `1 BAR`, `1/2`)")
        if has_rogue_draw_below:
            reasons.append("ad-hoc placeholder label `\"Draw below\"` instead of standard `- N + STEPS` bar grid")
        if has_rogue_cycle_steps:
            reasons.append("single cycle `STEPS` pill (e.g. `8 STEPS`) instead of `-` / `+` stepper")

        if reasons:
            drifted_panels.append((rel, reasons))
            issues.append({
                "kind": "move-standard-drift",
                "severity": "error",
                "needs_approval": True,
                "panel_id": rel,
                "file": rel,
                "line": 1,
                "msg": (
                    f"NEEDS_APPROVAL [ask Dane] (`{rel}`): MOVE panel drifts from the Dane Audio standard — "
                    f"{'; '.join(reasons)}. Reuse the plugin's existing canonical MOVE component or ask Dane before shipping a different layout."
                ),
            })
        elif triggers_ok and rates_ok:
            canonical_panels.append(rel)

    # Rule 2: Catch sections inventing their own separate non-standard MOVE panel when a canonical one already lives in the plugin
    if len(move_files) >= 2 and canonical_panels and drifted_panels:
        can_str = ", ".join(f"`{x}`" for x in canonical_panels[:3])
        dup_targets = [x[0] for x in drifted_panels]
        dup_str = ", ".join(f"`{x}`" for x in dup_targets[:3])
        issues.append({
            "kind": "section-duplicate-standard-ui",
            "severity": "error",
            "needs_approval": True,
            "panel_id": "duplicate-move-panel",
            "file": dup_targets[0],
            "line": 1,
            "msg": (
                f"NEEDS_APPROVAL [ask Dane]: Plugin already has canonical MOVE standard ({can_str}), "
                f"but another section built its own non-standard MOVE layout ({dup_str}). "
                "Reuse the existing shared/canonical MOVE component instead of inventing a custom one — or ask Dane first and record approval in `accepted_deviations`."
            ),
        })

    # Screenshot OCR checks for MOVE panels
    for p in _expand_pictures(pictures):
        o = _ocr_picture(p)
        bname = os.path.basename(p)
        texts = [(t.get("text") or "").strip() for t in o.get("texts", []) if (t.get("text") or "").strip()]
        joined = " \n ".join(texts)
        mode_hits = sum(1 for tok in ("RANDOM", "PATTERN", "HUMAN", "PUSH") if re.search(rf"\b{tok}\b", joined, re.I))
        if mode_hits < 3:
            continue

        has_grid_ocr = any(re.search(r"\bGRID\b", tx, re.I) for tx in texts)
        has_audio_ocr = any(re.search(r"\bAUDIO\b", tx, re.I) for tx in texts)
        rate_ocr_hits = sum(
            1 for rtok in rate_tokens
            if any(rtok.lower() in tx.lower() for tx in texts)
        )
        has_draw_below = any("draw below" in tx.lower() for tx in texts)
        has_cycle_steps = any(re.match(r"^\d+\s+STEPS$", tx, re.I) for tx in texts)

        if has_grid_ocr and not has_audio_ocr:
            issues.append({
                "kind": "move-standard-ocr-triggers",
                "severity": "error",
                "needs_approval": True,
                "panel_id": bname,
                "file": bname,
                "line": 0,
                "msg": (
                    f"NEEDS_APPROVAL [ask Dane] (`{bname}`): Open MOVE panel shows `GRID` without `AUDIO` / `AUDIO + GRID` "
                    "(trigger selector collapsed instead of matching standard MOVE panel)."
                ),
            })
        if rate_ocr_hits < 3:
            issues.append({
                "kind": "move-standard-ocr-rates",
                "severity": "error",
                "needs_approval": True,
                "panel_id": bname,
                "file": bname,
                "line": 0,
                "msg": (
                    f"NEEDS_APPROVAL [ask Dane] (`{bname}`): Open MOVE panel shows only {rate_ocr_hits} rate label(s) "
                    "instead of the standard multi-rate buttons (`1/4`, `1/8`, `1/16`, `1/32`, `1/64`, `1 BAR`, `1/2`)."
                ),
            })
        if has_draw_below or has_cycle_steps:
            why = []
            if has_draw_below:
                why.append('`Draw below`')
            if has_cycle_steps:
                why.append('single cycle `N STEPS` pill')
            issues.append({
                "kind": "move-standard-ocr-drift",
                "severity": "error",
                "needs_approval": True,
                "panel_id": bname,
                "file": bname,
                "line": 0,
                "msg": (
                    f"NEEDS_APPROVAL [ask Dane] (`{bname}`): MOVE panel invented non-standard controls ({', '.join(why)}) "
                    "instead of reusing the plugin's canonical MOVE layout."
                ),
            })

    dev_rxs = [re.compile(x["match"] if isinstance(x, dict) else str(x), re.I) for x in (accepted_deviations or [])]
    filtered = []
    suppressed = []
    for iss in issues:
        if any(rx.search(iss["msg"]) or rx.search(iss.get("file", "")) or rx.search(iss.get("kind", "")) for rx in dev_rxs):
            suppressed.append(iss)
        else:
            filtered.append(iss)
    kept, acc_sup = _apply_accepted(filtered, accepted)
    suppressed.extend(acc_sup)

    errs = [i for i in kept if i["severity"] == "error"]
    clean = len(errs) == 0
    res = {
        "check": "ui-section-consistency",
        "files_scanned": len(prod_files),
        "move_panels_found": [r for r, _ in move_files],
        "pictures_scanned": len(_expand_pictures(pictures)),
        "errors": len(errs),
        "warnings": 0,
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-section-consistency.json"), "w"), indent=2)
    lines = [
        f"# UI Section Consistency Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(prod_files)} source files, {res['pictures_scanned']} pictures. Found {len(move_files)} MOVE panel file(s). {len(errs)} errors.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[ERROR]** `{iss['kind']}`: {iss['msg']}")
    if not kept:
        lines.append("- Clean: all MOVE panels & added sections match the plugin's existing standard.")
    open(os.path.join(out_dir, "UI-SECTION-CONSISTENCY.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ui_section_consistency(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-section-consistency")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_section_consistency(a.out, source_dir=a.source, pictures=a.pictures)
    print(f"[ui-section-consistency] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err) -> {a.out}/UI-SECTION-CONSISTENCY.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ 11. UI-TEXT-ALIGNMENT (2026-12-17)
def check_button_text_alignment(pic_path, ocr_data=None):
    """Detect button/pill labels jammed against an edge or off-center inside their pill box."""
    try:
        from PIL import Image
        import numpy as np
        arr = np.asarray(Image.open(pic_path).convert("RGB"), dtype=np.float32)
    except Exception:
        return []
    ocr = ocr_data if ocr_data is not None else _ocr_picture(pic_path)
    H, W, _ = arr.shape
    texts = ocr.get("texts", [])
    findings = []
    bname = os.path.basename(pic_path)

    for idx, t in enumerate(texts):
        txt = (t.get("text") or "").strip()
        if len(txt) < 2:
            continue
        tx0, ty0, tw, th = int(round(t["x"])), int(round(t["y"])), int(round(t["w"])), int(round(t["h"]))
        tx1, ty1 = tx0 + tw, ty0 + th
        if th < 7 or tw < 12 or ty0 < 4 or ty1 >= H - 4:
            continue

        pad_v = max(3, min(8, th // 3))
        y_up0, y_up1 = max(0, ty0 - pad_v - 2), max(1, ty0 - 2)
        y_dn0, y_dn1 = min(H - 1, ty1 + 2), min(H, ty1 + pad_v + 2)
        x_s0, x_s1 = max(0, tx0 + 2), min(W, tx1 - 2)
        if x_s1 <= x_s0 + 4 or y_up1 <= y_up0 or y_dn1 <= y_dn0:
            continue
        strip_up = arr[y_up0:y_up1, x_s0:x_s1].reshape(-1, 3)
        strip_dn = arr[y_dn0:y_dn1, x_s0:x_s1].reshape(-1, 3)
        bg_up = np.median(strip_up, axis=0)
        bg_dn = np.median(strip_dn, axis=0)
        if float(np.max(np.abs(bg_up - bg_dn))) > 22.0:
            continue
        bg = 0.5 * (bg_up + bg_dn)
        if float(np.median(np.abs(strip_up - bg_up))) > 10.0 or float(np.median(np.abs(strip_dn - bg_dn))) > 10.0:
            continue

        def row_pair_ok(x):
            u_ok = float(np.max(np.abs(arr[y_up0:y_up1, x].mean(axis=0) - bg_up))) <= 16.0
            d_ok = float(np.max(np.abs(arr[y_dn0:y_dn1, x].mean(axis=0) - bg_dn))) <= 16.0
            return u_ok and d_ok

        seed_x = None
        for sx in range(max(0, (tx0 + tx1) // 2), min(W - 1, tx1)):
            if row_pair_ok(sx):
                seed_x = sx
                break
        if seed_x is None:
            continue
        px0 = seed_x
        while px0 > 0 and row_pair_ok(px0 - 1):
            px0 -= 1
        px1 = seed_x
        while px1 < W - 1 and row_pair_ok(px1 + 1):
            px1 += 1
        pw = px1 - px0
        if pw < tw + 2 or pw > min(W * 0.55, max(tw * 3.5, 420)) or px0 <= 1 or px1 >= W - 2:
            continue

        probe_xs = [x for x in range(px0 + 4, px1 - 4, max(1, pw // 12)) if not (tx0 - 2 <= x <= tx1 + 2)]
        if not probe_xs:
            probe_xs = [seed_x]

        def row_ok_y(y, ref_bg):
            vals = arr[y, probe_xs]
            return float(np.median(np.max(np.abs(vals - ref_bg), axis=1))) <= 16.0

        py0 = y_up0
        while py0 > 0 and row_ok_y(py0 - 1, bg_up):
            py0 -= 1
        py1 = y_dn1 - 1
        while py1 < H - 1 and row_ok_y(py1 + 1, bg_dn):
            py1 += 1
        ph = py1 - py0
        if ph < th + 4 or ph > max(90, int(th * 3.5)):
            continue

        out_l = arr[max(py0 + 2, y_up0):min(py1 - 2, y_dn1), max(0, px0 - 6):max(1, px0 - 1)]
        out_r = arr[max(py0 + 2, y_up0):min(py1 - 2, y_dn1), min(W - 1, px1 + 2):min(W, px1 + 7)]
        brd_l = arr[max(py0 + 2, y_up0):min(py1 - 2, y_dn1), max(0, px0 - 3):max(1, px0 + 1)]
        brd_r = arr[max(py0 + 2, y_up0):min(py1 - 2, y_dn1), min(W - 1, px1 - 1):min(W, px1 + 3)]
        if out_l.size == 0 or out_r.size == 0:
            continue
        diff_l = float(np.max(np.abs(np.median(out_l.reshape(-1, 3), axis=0) - bg)))
        diff_r = float(np.max(np.abs(np.median(out_r.reshape(-1, 3), axis=0) - bg)))
        bdiff_l = float(np.max(np.abs(brd_l - bg))) if brd_l.size else 0.0
        bdiff_r = float(np.max(np.abs(brd_r - bg))) if brd_r.size else 0.0
        if min(max(diff_l, bdiff_l * 0.8), max(diff_r, bdiff_r * 0.8)) < 12.0:
            continue

        other_inside = False
        for j, o in enumerate(texts):
            if j == idx:
                continue
            ocx = o["x"] + o["w"] * 0.5
            ocy = o["y"] + o["h"] * 0.5
            if px0 <= ocx <= px1 and py0 <= ocy <= py1:
                other_inside = True
                break
        if other_inside:
            continue

        left_pad = tx0 - px0
        right_pad = px1 - tx1
        top_pad = ty0 - py0
        bot_pad = py1 - ty1
        free_x = left_pad + right_pad
        asym_x = abs(left_pad - right_pad)

        er_y0, er_y1 = py0 + 4, py1 - 4
        has_icon_on_empty_side = False
        if er_y1 > er_y0:
            if left_pad < right_pad:
                ex0, ex1 = min(W - 1, tx1 + 4), max(0, px1 - 3)
            else:
                ex0, ex1 = min(W - 1, px0 + 3), max(0, tx0 - 4)
            if ex1 > ex0:
                empty_region = arr[er_y0:er_y1, ex0:ex1]
                er_diff = np.max(np.abs(empty_region - bg), axis=2)
                if int((er_diff >= 35.0).sum()) >= max(8, int(th * 0.6)):
                    has_icon_on_empty_side = True
        if has_icon_on_empty_side:
            continue

        edge_jam = min(left_pad, right_pad) <= max(2, int(0.10 * th)) and max(left_pad, right_pad) >= max(14, int(0.65 * th))
        off_center = (
            free_x >= max(20, int(0.9 * th))
            and asym_x >= max(16, int(0.75 * th))
            and (max(0, min(left_pad, right_pad)) / max(1.0, max(left_pad, right_pad)) < 0.30)
        )
        vert_off = min(top_pad, bot_pad) <= 1 and max(top_pad, bot_pad) >= max(8, int(0.45 * th))

        box = {"x": px0, "y": py0, "w": pw, "h": ph, "text": txt, "left_pad": left_pad, "right_pad": right_pad, "top_pad": top_pad, "bot_pad": bot_pad}
        if edge_jam:
            findings.append((
                "button-text-edge-collision",
                f"{bname}: pill/button `{txt}` touches its border (left_pad={left_pad}px, right_pad={right_pad}px in {pw}x{ph}px box) — center label inside component bounds.",
                box,
            ))
        elif off_center:
            findings.append((
                "button-text-off-center",
                f"{bname}: pill/button `{txt}` is off-center horizontally (left_pad={left_pad}px vs right_pad={right_pad}px, asym={asym_x}px).",
                box,
            ))
        elif vert_off:
            findings.append((
                "button-text-vertical-off-center",
                f"{bname}: pill/button `{txt}` is off-center vertically (top_pad={top_pad}px vs bot_pad={bot_pad}px).",
                box,
            ))
    return findings


def audit_ui_text_alignment(out_dir, source_dir=None, pictures=None, accepted=None):
    """Detect off-center or edge-colliding text inside pill/button controls across screenshots (and left-justified button draws in source)."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []
    crops = []

    prod_files = [
        item for item in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor|ClickAll|Snap\.)", item[0])
    ]
    left_btn_rx = re.compile(r"(?:drawButtonText|drawToggleButton|paintButton|drawFittedText)[\s\S]{0,180}Justification::(?:centredLeft|left)\b")
    menu_ctx_rx = re.compile(r"(menu|popup|dropdown|combo|row|list|preset|tree|tooltip)", re.I)
    for rel, _, _, _, stripped in prod_files:
        if menu_ctx_rx.search(rel):
            continue
        m = left_btn_rx.search(stripped)
        if m:
            lno = stripped[:m.start()].count("\n") + 1
            win = "\n".join(stripped.splitlines()[max(0, lno - 4):lno + 6])
            if not menu_ctx_rx.search(win):
                issues.append({
                    "kind": "button-left-justified-source",
                    "severity": "warning",
                    "file": rel,
                    "line": lno,
                    "msg": f"`{rel}:{lno}` uses `Justification::centredLeft`/`left` inside a button draw routine — verify pill/button labels use `Justification::centred`.",
                })

    pics = _expand_pictures(pictures)
    for pp in pics:
        for kind, msg, box in check_button_text_alignment(pp):
            issues.append({
                "kind": kind,
                "severity": "error",
                "file": os.path.basename(pp),
                "line": int(box["y"]),
                "msg": msg,
            })
            crops.append((pp, box))

    if crops:
        try:
            from PIL import Image, ImageDraw
            tiles = []
            for p, t in crops[:30]:
                im = Image.open(p).convert("RGB")
                x, y, w, h = t["x"], t["y"], t["w"], t["h"]
                pad = 32
                c = im.crop((max(0, int(x - pad)), max(0, int(y - pad)), min(im.width, int(x + w + pad)), min(im.height, int(y + h + pad))))
                dr = ImageDraw.Draw(c)
                dr.rectangle([min(pad, x), min(pad, y), min(pad, x) + w, min(pad, y) + h], outline=(255, 50, 50), width=2)
                tiles.append(c)
            if tiles:
                W = min(1400, max(t.width for t in tiles))
                H = sum(t.height + 8 for t in tiles)
                sheet = Image.new("RGB", (W, H), (14, 14, 16))
                yy = 0
                for tl in tiles:
                    sheet.paste(tl, (0, yy))
                    yy += tl.height + 8
                sheet.save(os.path.join(out_dir, "findings.png"))
        except Exception:
            pass

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warning"]
    clean = len(errs) == 0
    res = {
        "check": "ui-text-alignment",
        "files_scanned": len(prod_files),
        "pictures_scanned": len(pics),
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-text-alignment.json"), "w"), indent=2)
    lines = [
        f"# UI Text Alignment Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(prod_files)} source files, {len(pics)} pictures. {len(errs)} errors, {len(warns)} warnings.",
        "",
    ]
    for iss in kept:
        tag = "[WARNING]" if iss["severity"] == "warning" else "[ERROR]"
        lines.append(f"- **{tag}** `{iss['kind']}`: {iss['msg']}")
    if not kept:
        lines.append("- Clean: all detected pill/button labels are centered with balanced padding.")
    open(os.path.join(out_dir, "UI-TEXT-ALIGNMENT.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ui_text_alignment(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-text-alignment")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_text_alignment(a.out, source_dir=a.source, pictures=a.pictures)
    print(f"[ui-text-alignment] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err, {res['warnings']} warn) -> {a.out}/UI-TEXT-ALIGNMENT.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ 12. UI-CONTROL-READOUTS (2026-12-17)
def audit_ui_control_readouts(
    out_dir,
    source_dir=None,
    pictures=None,
    layout_path=None,
    spec_path=None,
    accepted_numberless_controls=None,
    accepted=None,
):
    """Verify every knob, fader, and dual-thumb slider shows a live numeric readout (always-visible OR hover/drag callout bubble)."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    prod_files = [
        item for item in files
        if not re.search(r"(^Tests/|Tools/|OriginalPluginForComparison|StudyEditor|ClickAll|Snap\.)", item[0])
    ]
    all_code = "\n".join(item[4] for item in prod_files)

    # Layer 1: Custom-painted continuous controls (e.g. Paint.inc / paint(Graphics&))
    paint_blocks = []
    for rel, _, _, _, stripped in prod_files:
        for m in re.finditer(r"void\s+paint\s*\([^\)]*\)[^{]*\{", stripped):
            start = m.start()
            # Walk braces from '{' to matching '}'
            depth = 0
            idx = m.end() - 1
            while idx < len(stripped):
                ch = stripped[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        paint_blocks.append((rel, stripped[start:idx + 1]))
                        break
                idx += 1

    has_live_paint_bubble = False
    for _, body in paint_blocks:
        if re.search(
            r"\b(hover\w*|isMouseOver\w*|mouseOver\w*|draw\w*Bubble|callout)\b[\s\S]{0,220}\b(readout|format\w*|getCurrentValueAsText|getTextFromValue|drawText|drawFittedText|bubble|callout|valuePopup)\b",
            body,
            re.I,
        ):
            has_live_paint_bubble = True
            break

    non_knob_rx = re.compile(r"^(?:peak|peaks|meter|energy|rms|vu|gr|gainreduction|phase|lfo|wave|waveform|led|glow|alpha|spectrum|fft)", re.I)
    if paint_blocks and not has_live_paint_bubble:
        paint_all = "\n".join(b for _, b in paint_blocks)
        for rel, body in paint_blocks:
            drawn_ids = []
            # Direct calls like norm(HP), norm(DHP), norm(Pre), norm(Low), mixKnob()
            for m in re.finditer(r"\bnorm\s*\(\s*([A-Za-z_]\w*)(?:\s*\+\s*[A-Za-z0-9_]+)?\s*\)", body):
                pid = m.group(1)
                if pid in ("i", "j", "k", "idx", "index", "c", "ch", "band"):
                    continue
                if non_knob_rx.match(pid):
                    continue
                if pid not in drawn_ids:
                    drawn_ids.append(pid)
            # Brace initializer loops like for (int i : {HP, LP}) { ... norm(i) ... }
            for m in re.finditer(r"for\s*\([^)]*:\s*\{([^}]+)\}\s*\)[^{]{0,60}\{([^}]{0,260})\}", body):
                if "norm(" in m.group(2):
                    for pid in re.findall(r"\b([A-Za-z_]\w*)\b", m.group(1)):
                        if not non_knob_rx.match(pid) and pid not in drawn_ids:
                            drawn_ids.append(pid)

            for pid in drawn_ids:
                # Does paint() format or draw the numeric value of pid anywhere?
                # (Static literal labels like `"PRE   ms"` do NOT count — require readout/format/text-from-value/value string of pid.)
                has_id_readout = bool(
                    re.search(rf"\b(?:readout|format\w*|valueText|valueString|textFor|displayValue)\s*\(\s*{re.escape(pid)}(?:\s*\+|\s*\))", body)
                    or re.search(rf"(?:drawText|drawFittedText|setText|label\s*\()[^\n;]*\b{re.escape(pid)}\b", body)
                    and re.search(rf"(?:readout|String|getText|getCurrentValueAsText|p\.get)\s*\([^\n;]*\b{re.escape(pid)}\b", body)
                    or re.search(rf"(?:dial|knob|slider|fader)\s*\([^\n;]*\bnorm\s*\(\s*{re.escape(pid)}\s*\)[^\n;]*(?:readout|format\w*|String|getText)", body)
                )
                # Curve parameters like Shape embedded cleanly next to an adjacent parameter readout (e.g. Duck) are exempted only if pid itself is NOT targeted by mouseDrag
                if not has_id_readout:
                    is_direct_control = bool(
                        re.search(
                            rf"(?:active\s*==\s*{re.escape(pid)}|(?:norm|dial|rail|silver|knob|slider|fader)\s*\([^;\n]*\b{re.escape(pid)}\b|\b{re.escape(pid)}\b[^\n;]{{0,80}}(?:norm|mouseDrag|0\.f|specs|dial|rail|silver))",
                            all_code,
                        )
                    )
                    if is_direct_control:
                        issues.append({
                            "kind": "control-missing-visible-readout",
                            "severity": "error",
                            "needs_approval": True,
                            "control_id": pid,
                            "file": rel,
                            "line": 1,
                            "msg": (
                                f"NEEDS_APPROVAL [ask Dane] (`{rel}`): Continuous control `{pid}` is drawn without an always-visible numeric readout "
                                "or a live hover/drag value callout bubble in `paint()` — add live numeric feedback (e.g. `20ms`, `20Hz`, `-3%`) so users see values move."
                            ),
                        })

    # Layer 2: Standard JUCE Slider::NoTextBox audit (grouped by directory+stem)
    shared_laf_draws_value = bool(
        re.search(
            r"(?:drawRotarySlider|drawLinearSlider)[\s\S]{0,600}(?:getTextFromValue|getCurrentValueAsText|valueText|readout|valStr|drawText|drawFittedText)",
            all_code,
        )
        or re.search(r"(?:Slider::TextBoxBelow|Slider::TextBoxAbove|Slider::TextBoxRight|Slider::TextBoxLeft)", all_code)
        and not re.search(r"NoTextBox", all_code)
    )
    units = {}
    unit_order = []
    for rel, _, _, _, stripped in prod_files:
        stem = os.path.splitext(rel)[0]
        if stem not in units:
            units[stem] = {"rels": [], "code": []}
            unit_order.append(stem)
        units[stem]["rels"].append(rel)
        units[stem]["code"].append(stripped)

    for stem in unit_order:
        rel = units[stem]["rels"][0]
        code = "\n".join(units[stem]["code"])
        m_ntb = re.search(r"Slider::NoTextBox", code)
        if not m_ntb:
            continue
        is_reusable_slider_subclass = bool(re.search(r"class\s+\w+\s*:\s*public\s+(?:juce::)?Slider\b", code))
        has_popup = bool(re.search(r"setPopupDisplayEnabled\s*\(\s*true\b", code) or (is_reusable_slider_subclass and re.search(r"drawBubble|getSliderPopupFont", code)))
        has_draw = bool(re.search(
            r"(?:drawText|drawFittedText|setText)[\s\S]{0,260}(?:getTextFromValue|getCurrentValueAsText|getValue\s*\(|format|readout|valueText|valStr|pLabel|Pan C|dB|Hz|ms|%)",
            code,
            re.I,
        ))
        has_companion = bool(re.search(r"(?:valueLabel|valLabel|readoutLabel|valueBubble|hoverBubble|ValueCell|ParamCell|readout\s*\()", code, re.I))
        has_shared_laf_draw = bool(re.search(r"(?:drawRotarySlider|drawLinearSlider)[\s\S]{0,600}(?:getTextFromValue|getCurrentValueAsText|valueText|readout)", all_code))
        if not (has_popup or has_draw or has_companion or has_shared_laf_draw):
            lno = code[:m_ntb.start()].count("\n") + 1
            issues.append({
                "kind": "slider-notextbox-no-readout",
                "severity": "error",
                "needs_approval": True,
                "control_id": os.path.basename(rel),
                "file": rel,
                "line": lno,
                "msg": (
                    f"NEEDS_APPROVAL [ask Dane] (`{rel}:{lno}`): Slider sets `Slider::NoTextBox` without `setPopupDisplayEnabled(true)`, "
                    "a hover/drag value bubble, or a companion live value readout."
                ),
            })

    # Layer 3a: Live motion + moving numeric readout spec (when --spec provided)
    if spec_path and os.path.isfile(spec_path):
        import states as ST
        st_res = ST.check_states(spec_path, os.path.join(out_dir, "states_readouts"))
        for r in st_res.get("results", []):
            if not r.get("pass"):
                issues.append({
                    "kind": "control-readout-not-moving",
                    "severity": "error",
                    "needs_approval": False,
                    "control_id": r["id"],
                    "file": os.path.basename(spec_path),
                    "line": 0,
                    "msg": f"`{r['id']}` failed live value motion verification: {r['reason']}",
                })

    # Layer 3b: Layout + screenshot OCR verification (when layout + screenshots provided and no live paint hover bubble overrides static view)
    pics = _expand_pictures(pictures)
    if layout_path and os.path.isfile(layout_path) and pics and not has_live_paint_bubble:
        import layout_audit as LA
        _, items, _ = LA.load_layout_spec(layout_path=layout_path)
        num_rx = re.compile(r"(?:[+-]?\d+(?:\.\d+)?|\d+/\d+[DT]?)", re.I)
        cont_kinds = {"knob", "dial", "slider", "fader", "range", "range-slider"}
        for p in pics:
            o = _ocr_picture(p)
            texts = o.get("texts", [])
            if not texts:
                continue
            for it in items:
                if str(it.get("kind", "")).lower() not in cont_kinds:
                    continue
                bx, by, bw, bh = it["x"], it["y"], it["w"], it["h"]
                pad = max(24, int(0.45 * max(bw, bh)))
                has_num = any(
                    num_rx.search(t.get("text", ""))
                    and (bx - pad) <= (t["x"] + t["w"] * 0.5) <= (bx + bw + pad)
                    and (by - pad) <= (t["y"] + t["h"] * 0.5) <= (by + bh + pad)
                    for t in texts
                )
                if not has_num:
                    issues.append({
                        "kind": "control-no-number-in-screenshot",
                        "severity": "error",
                        "needs_approval": True,
                        "control_id": it["id"],
                        "file": os.path.basename(p),
                        "line": int(by),
                        "msg": (
                            f"NEEDS_APPROVAL [ask Dane] (`{os.path.basename(p)}`): Control `{it['id']}` ({it.get('kind')}) has no visible number in or near its box — "
                            "show a permanent readout or live hover/drag value bubble."
                        ),
                    })

    num_rxs = [re.compile(x["match"] if isinstance(x, dict) else str(x), re.I) for x in (accepted_numberless_controls or [])]
    filtered = []
    suppressed = []
    for iss in issues:
        if any(rx.search(iss.get("control_id", "")) or rx.search(iss["msg"]) or rx.search(iss.get("file", "")) for rx in num_rxs):
            suppressed.append(iss)
        else:
            filtered.append(iss)
    kept, acc_sup = _apply_accepted(filtered, accepted)
    suppressed.extend(acc_sup)

    errs = [i for i in kept if i["severity"] == "error"]
    clean = len(errs) == 0
    res = {
        "check": "ui-control-readouts",
        "files_scanned": len(prod_files),
        "pictures_scanned": len(pics),
        "has_live_paint_bubble": has_live_paint_bubble,
        "errors": len(errs),
        "warnings": 0,
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-control-readouts.json"), "w"), indent=2)
    lines = [
        f"# UI Control Readouts Audit: {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(prod_files)} source files, {len(pics)} pictures (live_hover_bubble={has_live_paint_bubble}). {len(errs)} errors.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[ERROR]** `{iss['kind']}`: {iss['msg']}")
    if not kept:
        lines.append("- Clean: all knobs, faders, and sliders provide a live visible or hover/drag numeric readout.")
    open(os.path.join(out_dir, "UI-CONTROL-READOUTS.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ui_control_readouts(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ui-control-readouts")
    ap.add_argument("--source")
    ap.add_argument("--pictures", nargs="*")
    ap.add_argument("--layout")
    ap.add_argument("--spec")
    ap.add_argument("--accepted-numberless-control", action="append", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_control_readouts(
        a.out,
        source_dir=a.source,
        pictures=a.pictures,
        layout_path=a.layout,
        spec_path=a.spec,
        accepted_numberless_controls=a.accepted_numberless_control,
    )
    print(f"[ui-control-readouts] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err) -> {a.out}/UI-CONTROL-READOUTS.md")
    return 0 if res["pass"] else 1


# ------------------------------------------------------------------ 13. REF-PARITY (2026-12-17)
_REF_PARITY_STOPWORDS = {"the", "a", "an", "to", "of", "in", "on", "for", "with", "into", "your", "all"}
_REF_PARITY_BOILERPLATE = {
    "activate", "demo", "trial", "register", "buy now", "license", "unlicensed",
    "catapult audio", "ok", "cancel", "close", "yes", "no", "on", "off",
}
_REF_PARITY_IDLE_PHRASES = (
    "drop wav", "drop audio", "waiting for audio", "no audio captured",
    "load a file to begin", "click capture to start",
)
_REF_PARITY_VALUE_RX = re.compile(
    r"^(?:[+-]?\d+(?:[.,:]\d+)?\s*(?:%|db|ms|s|hz|khz|x|st|bars?|bpm)?|\d+/\d+|bar\.?\s*\d+)$",
    re.IGNORECASE,
)


def _norm_ref_label(text):
    s = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()
    return s


def _sig_words(norm_text):
    ws = [w for w in norm_text.split() if len(w) >= 2 and w not in _REF_PARITY_STOPWORDS]
    return ws if ws else [w for w in norm_text.split() if w]


def _extract_ui_feature_tokens(pic_path):
    """Extract normalized UI control/feature labels from a screenshot via ImgTool/.ocr.json."""
    ocr = _ocr_picture(pic_path)
    items = []
    seen = set()
    for t in ocr.get("texts", []):
        raw = re.sub(r"\s+", " ", str(t.get("text") or "")).strip()
        if len(raw) < 2:
            continue
        # Skip window title breadcrumbs / file paths (e.g. "Throw-On/6-BrieVOX - ... (ACTUAL)")
        if ("/" in raw and len(raw) > 12 and not raw.endswith(")") and "1/" not in raw) or "(actual)" in raw.lower():
            continue
        # Skip DAW session counters like "Vocal, 0:34.9, 3 Throws..."
        if re.search(r"\b\d+:\d{2}(?:\.\d+)?\b", raw):
            continue
        # Split combined rows cleanly only if pipe/bullet separated; keep button phrases intact
        norm = _norm_ref_label(raw)
        if not norm or len(norm) < 2:
            continue
        if norm in _REF_PARITY_BOILERPLATE or raw.lower().startswith("by "):
            continue
        if _REF_PARITY_VALUE_RX.match(raw) or _REF_PARITY_VALUE_RX.match(norm):
            continue
        # Pure numbers / short noise tokens
        if re.fullmatch(r"[\d\W]+", norm):
            continue
        if norm in seen:
            continue
        seen.add(norm)
        items.append({
            "label": raw,
            "norm": norm,
            "words": _sig_words(norm),
            "x": t.get("x", 0),
            "y": t.get("y", 0),
            "w": t.get("w", 0),
            "h": t.get("h", 0),
            "source": os.path.basename(pic_path),
        })
    return items, ocr


def _match_feature_label(candidate_norms_and_words, target_labels):
    """Return True if any normalized target label is satisfied by OCR candidate labels."""
    all_norms = [c["norm"] for c in candidate_norms_and_words]
    joined = " " + " ".join(all_norms) + " "
    for lbl in target_labels:
        nt = _norm_ref_label(lbl)
        if not nt:
            continue
        if nt in all_norms or f" {nt} " in joined:
            return True
        tw = _sig_words(nt)
        for c in candidate_norms_and_words:
            cn = c["norm"]
            cw = set(c["words"])
            if len(nt) >= 5 and (nt in cn or (len(cn) >= 5 and cn in nt)):
                return True
            if tw and all(w in cw for w in tw):
                return True
    return False


def _collect_cpp_string_literals(source_dir):
    if not source_dir or not os.path.isdir(source_dir):
        return ""
    chunks = []
    for _, _, _, lines, _ in _walk_cpp(source_dir):
        for ln in lines:
            for m in re.finditer(r'"([^"\\]*(?:\\.[^"\\]*)*)"', ln):
                chunks.append(_norm_ref_label(m.group(1)))
    return " " + " ".join(chunks) + " "


def _render_ref_parity_sheet(out_path, ref_pics, our_pics, coverage, missing_count, passed):
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None
    if not ref_pics or not our_pics:
        return None
    try:
        im_r = Image.open(ref_pics[0]).convert("RGB")
        im_o = Image.open(our_pics[0]).convert("RGB")
    except Exception:
        return None
    target_h = max(360, min(680, max(im_r.height, im_o.height)))
    rw = max(240, int(round(im_r.width * (target_h / max(1, im_r.height)))))
    ow = max(240, int(round(im_o.width * (target_h / max(1, im_o.height)))))
    im_r = im_r.resize((rw, target_h), Image.Resampling.BILINEAR)
    im_o = im_o.resize((ow, target_h), Image.Resampling.BILINEAR)
    hdr = 54
    gap = 16
    sheet = Image.new("RGB", (rw + ow + gap * 3, target_h + hdr + gap), (18, 21, 28))
    d = ImageDraw.Draw(sheet)
    status_col = (56, 189, 108) if passed else (235, 82, 82)
    d.rectangle([0, 0, sheet.width, hdr], fill=(28, 32, 42))
    d.rectangle([0, hdr - 3, sheet.width, hdr], fill=status_col)
    status_txt = "PASS" if passed else "FAIL"
    d.text((14, 10), f"REF-PARITY {status_txt} | feature coverage: {coverage * 100:.0f}% | missing: {missing_count}", fill=status_col)
    d.text((gap, 32), f"REFERENCE ({os.path.basename(ref_pics[0])})", fill=(210, 218, 230))
    d.text((gap * 2 + rw, 32), f"CANDIDATE / OURS ({os.path.basename(our_pics[0])})", fill=(210, 218, 230))
    sheet.paste(im_r, (gap, hdr))
    sheet.paste(im_o, (gap * 2 + rw, hdr))
    sheet.save(out_path)
    return out_path


def audit_ref_parity(
    out_dir,
    ref_pictures=None,
    our_pictures=None,
    inventory_path=None,
    source_dir=None,
    accepted_omissions=None,
    min_coverage=0.70,
    extract_inventory_path=None,
):
    """Compare populated-state UI screenshots of reference vs ours and enforce ref-inventory completeness."""
    os.makedirs(out_dir, exist_ok=True)
    ref_pics = _expand_pictures(ref_pictures)
    our_pics = _expand_pictures(our_pictures)
    accepted_norm = {_norm_ref_label(x) for x in (accepted_omissions or []) if _norm_ref_label(x)}

    ref_features = []
    seen_ref = set()
    ref_idle_hits = []
    for p in ref_pics:
        feats, ocr = _extract_ui_feature_tokens(p)
        raw_blob = " ".join(str(t.get("text") or "").lower() for t in ocr.get("texts", []))
        if any(ph in raw_blob for ph in _REF_PARITY_IDLE_PHRASES) and len(feats) < 6:
            ref_idle_hits.append(os.path.basename(p))
        for f in feats:
            if f["norm"] not in seen_ref:
                seen_ref.add(f["norm"])
                ref_features.append(f)

    if extract_inventory_path:
        inv_obj = {
            "reference_product": "",
            "populated_state_proof": "",
            "ref_pictures": ref_pics,
            "features": [
                {
                    "id": f"FEAT-{idx:02d}",
                    "label": f["label"],
                    "source": f["source"],
                    "status": "pending",
                    "our_label": "",
                    "reason": "",
                }
                for idx, f in enumerate(ref_features, 1)
            ],
        }
        os.makedirs(os.path.dirname(os.path.abspath(extract_inventory_path)), exist_ok=True)
        json.dump(inv_obj, open(extract_inventory_path, "w"), indent=2)
        res = {
            "check": "ref-parity",
            "mode": "extract",
            "pass": len(ref_features) >= 4 and not ref_idle_hits,
            "errors": 0 if (len(ref_features) >= 4 and not ref_idle_hits) else 1,
            "warnings": 0,
            "extracted": len(ref_features),
            "inventory": os.path.abspath(extract_inventory_path),
            "issues": [],
        }
        if len(ref_features) < 4 or ref_idle_hits:
            res["issues"].append({
                "severity": "error",
                "kind": "REF_IDLE_ONLY",
                "msg": f"Reference capture only shows {len(ref_features)} controls — capture populated/post-capture state before extracting.",
            })
        json.dump(res, open(os.path.join(out_dir, "ref-parity.json"), "w"), indent=2)
        return res

    issues = []
    if not ref_pics:
        issues.append({"severity": "error", "kind": "NO_REF_PICTURES", "msg": "No reference pictures supplied (--ref-pictures)."})
    if not our_pics:
        issues.append({"severity": "error", "kind": "NO_OUR_PICTURES", "msg": "No candidate/our pictures supplied (--our-pictures)."})

    our_features = []
    seen_our = set()
    our_idle_hits = []
    for p in our_pics:
        feats, ocr = _extract_ui_feature_tokens(p)
        raw_blob = " ".join(str(t.get("text") or "").lower() for t in ocr.get("texts", []))
        if any(ph in raw_blob for ph in _REF_PARITY_IDLE_PHRASES) and len(feats) < 6:
            our_idle_hits.append(os.path.basename(p))
        for f in feats:
            if f["norm"] not in seen_our:
                seen_our.add(f["norm"])
                our_features.append(f)

    if ref_pics and (len(ref_features) < 4 or ref_idle_hits):
        issues.append({
            "severity": "error",
            "kind": "REF_IDLE_ONLY",
            "msg": f"Reference capture looks idle/unpopulated ({len(ref_features)} UI labels found); load audio and capture active workspace.",
        })
    if our_pics and (len(our_features) < 4 or our_idle_hits):
        issues.append({
            "severity": "error",
            "kind": "OUR_IDLE_ONLY",
            "msg": f"Candidate capture looks idle/unpopulated ({len(our_features)} UI labels found); load audio and capture active workspace.",
        })

    cpp_blob = _collect_cpp_string_literals(source_dir)
    inv_aliases = {}
    inv_accepted = set()
    if inventory_path:
        if not os.path.isfile(inventory_path):
            issues.append({"severity": "error", "kind": "INVENTORY_NOT_FOUND", "msg": f"Inventory file missing: {inventory_path}"})
        else:
            try:
                inv = json.load(open(inventory_path, encoding="utf-8"))
            except Exception as e:
                inv = {}
                issues.append({"severity": "error", "kind": "INVENTORY_INVALID_JSON", "msg": f"Could not parse inventory JSON: {e}"})
            if isinstance(inv, dict):
                if not str(inv.get("populated_state_proof", "")).strip():
                    issues.append({
                        "severity": "error",
                        "kind": "INVENTORY_MISSING_PROOF",
                        "msg": "ref-inventory.json is missing `populated_state_proof` describing how the active post-capture state was captured.",
                    })
                rows = inv.get("features") or []
                if not rows:
                    issues.append({"severity": "error", "kind": "INVENTORY_EMPTY", "msg": "ref-inventory.json has no `features` entries."})
                for row in rows:
                    fid = row.get("id") or row.get("label") or "?"
                    lbl = str(row.get("label") or "").strip()
                    st = str(row.get("status") or "pending").strip().lower()
                    our_lbl = str(row.get("our_label") or "").strip()
                    reason = str(row.get("reason") or "").strip()
                    offscreen = bool(row.get("offscreen_state", False))
                    if lbl and our_lbl:
                        inv_aliases.setdefault(_norm_ref_label(lbl), []).append(our_lbl)
                    if st not in ("implemented", "intentionally_omitted", "intentionally_changed"):
                        issues.append({
                            "severity": "error",
                            "kind": "INVENTORY_INCOMPLETE",
                            "msg": f"Inventory item `{fid}` ({lbl}) still has status={st!r}; resolve every row before gate.",
                        })
                    elif st in ("intentionally_omitted", "intentionally_changed"):
                        if not reason:
                            issues.append({
                                "severity": "error",
                                "kind": "INVENTORY_MISSING_REASON",
                                "msg": f"Inventory item `{fid}` ({lbl}) marked {st} needs a non-empty `reason`.",
                            })
                        elif lbl:
                            inv_accepted.add(_norm_ref_label(lbl))
                    elif st == "implemented" and lbl:
                        targets = [our_lbl or lbl]
                        if our_lbl and lbl != our_lbl:
                            targets.append(lbl)
                        matched_ocr = (not offscreen) and bool(our_features) and _match_feature_label(our_features, targets)
                        matched_src = bool(cpp_blob) and any(_norm_ref_label(t) in cpp_blob for t in targets if _norm_ref_label(t))
                        if (not offscreen and our_features and not matched_ocr) or (offscreen and cpp_blob and not matched_src):
                            issues.append({
                                "severity": "error",
                                "kind": "INVENTORY_CLAIMED_BUT_MISSING",
                                "msg": f"Inventory claims `{fid}` ({lbl} -> {our_lbl or lbl}) is implemented, but it was not found in our captures/source.",
                            })

    matched = []
    omitted_ok = []
    missing = []
    for f in ref_features:
        fnorm = f["norm"]
        if fnorm in accepted_norm or fnorm in inv_accepted:
            omitted_ok.append(f["label"])
            continue
        targets = [f["label"]] + inv_aliases.get(fnorm, [])
        if _match_feature_label(our_features, targets):
            matched.append(f["label"])
        else:
            missing.append(f["label"])

    total_ref = len(ref_features)
    covered = len(matched) + len(omitted_ok)
    coverage = (covered / total_ref) if total_ref > 0 else 0.0
    if total_ref >= 4 and our_features and coverage < float(min_coverage):
        preview = ", ".join(missing[:14]) + (f" (+{len(missing) - 14} more)" if len(missing) > 14 else "")
        issues.append({
            "severity": "error",
            "kind": "REF_PARITY_LOW_COVERAGE",
            "msg": f"Reference parity {coverage * 100:.0f}% ({covered}/{total_ref}) is below required {min_coverage * 100:.0f}%. Missing from our build: {preview}",
        })

    errs = [x for x in issues if x["severity"] == "error"]
    warns = [x for x in issues if x["severity"] == "warning"]
    passed = len(errs) == 0
    sheet_path = _render_ref_parity_sheet(
        os.path.join(out_dir, "ref-parity-sheet.png"),
        ref_pics,
        our_pics,
        coverage,
        len(missing),
        passed,
    )
    res = {
        "check": "ref-parity",
        "pass": passed,
        "errors": len(errs),
        "warnings": len(warns),
        "coverage": round(coverage, 3),
        "min_coverage": float(min_coverage),
        "ref_feature_count": total_ref,
        "our_feature_count": len(our_features),
        "matched_features": matched,
        "accepted_omissions": omitted_ok,
        "missing_features": missing,
        "sheet": sheet_path,
        "issues": issues,
    }
    json.dump(res, open(os.path.join(out_dir, "ref-parity.json"), "w"), indent=2)
    lines = [
        f"# Reference Active-State Parity Audit: {'PASS' if passed else 'FAIL'}",
        f"Reference controls extracted: {total_ref} | Our build: {len(our_features)} | Coverage: {coverage * 100:.1f}% (min {min_coverage * 100:.0f}%).",
        "",
    ]
    if errs:
        lines.append("## Errors")
        for iss in errs:
            lines.append(f"- **[ERROR]** `{iss['kind']}`: {iss['msg']}")
    if missing:
        lines.append("")
        lines.append("## Unmatched Reference Controls/Labels")
        for m in missing:
            lines.append(f"- `{m}`")
    if not errs and not missing:
        lines.append("- Clean: populated-state UI matches reference features cleanly.")
    open(os.path.join(out_dir, "REF-PARITY.md"), "w").write("\n".join(lines) + "\n")
    return res


def main_ref_parity(argv):
    ap = argparse.ArgumentParser(prog="aim-bench ref-parity")
    ap.add_argument("--ref-pictures", nargs="*", required=True)
    ap.add_argument("--our-pictures", nargs="*")
    ap.add_argument("--inventory")
    ap.add_argument("--source")
    ap.add_argument("--accepted-omission", action="append", default=[])
    ap.add_argument("--min-coverage", type=float, default=0.70)
    ap.add_argument("--extract", help="Write starter ref-inventory.json to this path from --ref-pictures")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ref_parity(
        a.out,
        ref_pictures=a.ref_pictures,
        our_pictures=a.our_pictures,
        inventory_path=a.inventory,
        source_dir=a.source,
        accepted_omissions=a.accepted_omission,
        min_coverage=a.min_coverage,
        extract_inventory_path=a.extract,
    )
    if a.extract:
        print(f"[ref-parity] extracted {res.get('extracted', 0)} controls -> {a.extract}")
    else:
        print(f"[ref-parity] {'PASS' if res['pass'] else 'FAIL'} (coverage={res['coverage']*100:.0f}%, missing={len(res['missing_features'])}, err={res['errors']}) -> {a.out}/REF-PARITY.md")
    return 0 if res["pass"] else 1
