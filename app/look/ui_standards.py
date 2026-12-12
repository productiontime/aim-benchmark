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
            med_pop = np.median(im[slate], axis=0)
            return {
                "box": [int(xs[0]), int(ys[0]), box_w, box_h],
                "pixels": total,
                "popup_rgb": [int(med_pop[0]), int(med_pop[1]), int(med_pop[2])],
                "canvas_rgb": [int(med_r), int(med_g), int(med_b)],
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
def _check_eq_bottom_clamp_visual(pic_path):
    """Detect horizontal clamped EQ cut-filter runs sitting along the bottom plot border."""
    try:
        from PIL import Image
        import numpy as np
        arr = np.asarray(Image.open(pic_path).convert("RGB"), dtype=np.float32)
    except Exception:
        return []
    H, W, _ = arr.shape
    cmax = arr.max(axis=2)
    cmin = arr.min(axis=2)
    sat = (cmax - cmin) / (cmax + 1e-6)
    luma = arr.mean(axis=2)
    curve = (cmax >= 120.0) & (sat >= 0.22)
    found = []
    seen_y = []
    for y in range(int(H * 0.15), H - 4):
        xs = np.where(curve[y])[0]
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
                if not any(abs(y - py) <= 4 for py in seen_y):
                    seen_y.append(y)
                    side = "Low Cut (left)" if r_rows >= l_rows else "High Cut (right)"
                    found.append((y, s, e, e - s, side))
    return found


def audit_eq_filter_behavior(out_dir, source_dir=None, bundle=None, eq_config=None, require_eq=False, accepted=None, pictures=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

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
            bh = os.path.join(AIM_VER_DIR, "bin", "BenchHost.exe" if os.name == "nt" else "BenchHost")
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
        for y_px, x0_px, x1_px, run_len, side in _check_eq_bottom_clamp_visual(pp):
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
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "summary_note": note,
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
                                f"(`{lit[:60]}`). Remove reference branding and use your own product identity."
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
                        f"found in `{rel}:{hit_ln}`. Ask the project owner whether to KEEP this icon (and approve it in `accepted_icons`), "
                        "REMOVE it, or REPLACE it with an approved product brand asset."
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
                            f"`{bname}` (`{txt}`). Ask the project owner whether to KEEP, REMOVE, or REPLACE it with an approved product mark."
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
REF_SPECTRUM_GOOD_BAD = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "spectrum-good-proq3-vs-bad-dc.png")
REF_SPECTRUM_BOXY = os.path.join(AIM_VER_DIR, "signals", "visual-refs", "spectrum-bad-boxy-example.png")
REF_KICK_WAV = os.path.join(AIM_VER_DIR, "signals", "ref-kick-lonlioni-04.wav")
REF_KICK_LOOP_WAV = os.path.join(AIM_VER_DIR, "signals", "ref-kick-lonlioni-04-120bpm.wav")


def _detect_boxy_spectrum_stairsteps(png_path):
    """Detect flat horizontal stair-step plateaus on neutral-grey FFT spectrum curves."""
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
    neutral = (np.abs(r - g) < 10) & (np.abs(g - b) < 10) & (r >= 68) & (r <= 178)
    luma = (r + g + b) // 3
    y_lo, y_hi = int(H * 0.22), int(H * 0.89)
    max_run = int(W * 0.45)

    plateaus = {}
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
                        bucket = y // 4
                        if bucket not in plateaus or run > plateaus[bucket][2]:
                            plateaus[bucket] = (y, x0, run)
                run = 0
        if 20 <= run <= max_run:
            x0 = W - run
            above_diff = float(np.median(luma[y, x0:W]) - np.median(luma[y - 3, x0:W]))
            if above_diff >= 12.0:
                bucket = y // 4
                if bucket not in plateaus or run > plateaus[bucket][2]:
                    plateaus[bucket] = (y, x0, run)
    return sorted(plateaus.values())


def audit_ui_spectrum(out_dir, source_dir=None, pictures=None, accepted=None):
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    spec_ui_files = []
    fft_cfg_files = []

    for rel, _, _, code_lines, stripped in files:
        has_fft_draw = bool(
            re.search(r"(fftMag|scSpectrum|specPath|spectrumPath|paintSpectrum)", stripped)
            and re.search(r"(Path|lineTo|paint)", stripped)
        )
        has_fft_cfg = bool(re.search(r"\b(kFftOrder|kFftSize|performFrequencyOnlyForwardTransform|dsp::FFT)\b", stripped))
        if has_fft_cfg:
            fft_cfg_files.append(rel)
            for m in re.finditer(r"\b(?:kFftOrder|fftOrder)\s*=\s*(\d+)", stripped):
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
                            f"for Pro-Q 3-smooth curves (reference: `{REF_SPECTRUM_GOOD_BAD}`)."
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

        if has_fft_draw:
            spec_ui_files.append(rel)
            last_int_bin_ln = -10
            for ln, line in enumerate(code_lines, 1):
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
        hits = _detect_boxy_spectrum_stairsteps(p)
        if len(hits) >= 2:
            issues.append({
                "kind": "boxy-stairstep-spectrum",
                "severity": "error",
                "file": os.path.basename(p),
                "line": 0,
                "msg": (
                    f"{os.path.basename(p)}: Boxy FFT stair-step spectrum detected ({len(hits)} horizontal plateau tiers >=20px, "
                    f"e.g. y={hits[0][0]} w={hits[0][2]}px, y={hits[1][0]} w={hits[1][2]}px). Use FFT >= 4096, log-bin interpolation, "
                    "and smooth curve rendering."
                ),
            })

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    note = f"{len(spec_ui_files)} spectrum UI file(s), {len(fft_cfg_files)} FFT file(s), {len(pics)} picture(s)"
    res = {
        "check": "ui-spectrum",
        "files_scanned": len(files),
        "pictures_scanned": len(pics),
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

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    warns = [i for i in kept if i["severity"] == "warn"]
    clean = len(errs) == 0
    note = f"{len(wave_files)} waveform file(s) ({len(osc_files)} oscilloscope)"
    res = {
        "check": "ui-waveform",
        "files_scanned": len(files),
        "waveform_files": wave_files,
        "errors": len(errs),
        "warnings": len(warns),
        "suppressed": len(suppressed),
        "pass": clean,
        "summary_note": note,
        "reference_kick_wav": REF_KICK_WAV,
        "reference_kick_loop_wav": REF_KICK_LOOP_WAV,
        "reference_standards": REF_DISPLAY_STANDARDS,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-waveform.json"), "w"), indent=2)
    lines = [
        f"# UI Waveform / Kick Scope Audit: {'PASS' if clean else 'FAIL'}",
        f"Checked {note}. {len(errs)} errors, {len(warns)} warnings.",
        f"Reference Kick Stimulus: `{REF_KICK_WAV}` (`120 BPM loop`: `{REF_KICK_LOOP_WAV}`)",
        f"Visual References (`1 Bar`, `1/2`, `1/4`, `1/8`): `{REF_DISPLAY_STANDARDS}`",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[{iss['severity'].upper()}]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: waveform buffers and curve strokes support crisp transient/cycle display.")
    open(os.path.join(out_dir, "UI-WAVEFORM.md"), "w").write("\n".join(lines) + "\n")
    return res


# ------------------------------------------------------------------ 7. UI-PRESETS-STANDARD (Preset Save UX)
def audit_ui_presets_standard(out_dir, source_dir=None, require_section_presets=None, require_folder_picker=None, accepted=None):
    """Verify full preset browser, Preset Save UX standard, and section/tab preset workflow."""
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
                "msg": f"{desc}.",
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
                    "(Save / Load / Copy / Paste / Start settings for individual sections or tabs, in a multi-section editor)."
                ),
            })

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
        f"# UI Presets Standard Audit: {'PASS' if clean else 'FAIL'}",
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
def audit_ui_chrome_standard(out_dir, source_dir=None, accepted=None):
    """Verify plug-in settings standard: Gear menu with Version, Hover Help toggle + TooltipWindow, and GUI size (down to 50%)."""
    os.makedirs(out_dir, exist_ok=True)
    files = _walk_cpp(source_dir)
    issues = []

    if not files:
        res = {"check": "ui-chrome-standard", "files_scanned": 0, "errors": 0, "warnings": 0, "pass": True, "issues": []}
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
                "and preset folder shortcut."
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

    kept, suppressed = _apply_accepted(issues, accepted)
    errs = [i for i in kept if i["severity"] == "error"]
    clean = len(errs) == 0
    res = {
        "check": "ui-chrome-standard",
        "files_scanned": len(files),
        "errors": len(errs),
        "warnings": 0,
        "suppressed": len(suppressed),
        "pass": clean,
        "issues": kept,
    }
    json.dump(res, open(os.path.join(out_dir, "ui-chrome-standard.json"), "w"), indent=2)
    lines = [
        f"# UI Chrome Standard Audit (Gear / Version / Hover Help / Size): {'PASS' if clean else 'FAIL'}",
        f"Scanned {len(files)} files. {len(errs)} errors.",
        "",
    ]
    for iss in kept:
        lines.append(f"- **[ERROR]** {iss['msg']}")
    if not kept:
        lines.append("- Clean: Gear menu, visible version, TooltipWindow hover help, and 50%-150% GUI size selector verified.")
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
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_ui_chrome_standard(a.out, source_dir=a.source)
    print(f"[ui-chrome-standard] {'PASS' if res['pass'] else 'FAIL'} ({res['errors']} err) -> {a.out}/UI-CHROME-STANDARD.md")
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
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = audit_eq_filter_behavior(a.out, source_dir=a.source, bundle=a.bundle, require_eq=a.require_eq, pictures=a.pictures)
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
