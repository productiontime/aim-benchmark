"""aim-bench states --spec <states.json> --out <dir>

Live control-state and meter-motion verifier for AIM Benchmark 0.10.0.
Verifies across captured frames (0% / 50% / 100% control travel, hover/pressed, or -24/-12/-3 dBFS meter audio)
that every control visibly updates inside its bounding box, optionally checks for outside-box bleed,
and confirms meters rise monotonically with input level. Writes states.json, STATES.md, states-sheet.png.
"""
import argparse, json, os, sys
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import common as C
import re
import subprocess

IMGTOOL = os.path.join(os.path.dirname(HERE), "bin", "ImgTool")


def _ocr_image(pic_path):
    cache = pic_path + ".ocr.json"
    if not os.path.exists(cache) and os.path.exists(IMGTOOL):
        subprocess.run([IMGTOOL, "ocr", pic_path, cache], capture_output=True)
    return json.load(open(cache)) if os.path.exists(cache) else {"texts": []}


def _extract_readout_tokens(ocr_data, box, img_w, img_h, scale=1.0, readout_box=None):
    """Extract numeric / note-value OCR tokens inside or around a control's box (including hover/drag callout bubbles)."""
    bx, by, bw, bh = [int(round(v * scale)) for v in (readout_box or box)]
    pad = 12 if readout_box else max(28, int(0.55 * max(bw, bh)))
    rx0, ry0 = max(0, bx - pad), max(0, by - pad)
    rx1, ry1 = min(img_w, bx + bw + pad), min(img_h, by + bh + pad)
    val_rx = re.compile(r"(?:[+-]?\d+(?:\.\d+)?(?:\s*(?:ms|s|Hz|kHz|dB|LUFS|%|st|BPM|:1|k))?|\d+/\d+[DT]?)", re.I)
    tokens = []
    for t in (ocr_data or {}).get("texts", []):
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        cx = float(t.get("x", 0)) + float(t.get("w", 0)) * 0.5
        cy = float(t.get("y", 0)) + float(t.get("h", 0)) * 0.5
        if rx0 <= cx <= rx1 and ry0 <= cy <= ry1:
            if val_rx.search(txt):
                tokens.append(txt)
    return tokens


def _resolve_boxes(spec):
    by_id = {}
    lp = spec.get("layout")
    if lp and os.path.exists(lp):
        import layout_audit as LA
        _, items, _ = LA.load_layout_spec(layout_path=lp)
        for it in items:
            by_id[it["id"]] = [it["x"], it["y"], it["w"], it["h"]]
    return by_id


def check_states(spec_or_path, out_dir, log=print):
    os.makedirs(out_dir, exist_ok=True)
    spec = json.load(open(spec_or_path)) if isinstance(spec_or_path, str) else dict(spec_or_path)
    base_dir = os.path.dirname(os.path.abspath(spec_or_path)) if isinstance(spec_or_path, str) else os.getcwd()
    scale = float(spec.get("scale", 1.0))
    check_bleed = bool(spec.get("check_bleed", False))
    min_pct = float(spec.get("min_change_pct", 1.5))
    min_diff = float(spec.get("min_mean_diff", 2.0))
    box_map = _resolve_boxes(spec)

    cache = {}
    def load_img(p):
        ap = p if os.path.isabs(p) else os.path.join(base_dir, p)
        if ap not in cache:
            cache[ap] = C.load(ap)
        return cache[ap]

    results = []
    tiles = []
    f_font = C.font(12)

    for ctl in spec.get("controls", []):
        cid = ctl["id"]
        kind = ctl.get("kind", "control")
        box = ctl.get("box") or box_map.get(cid)
        frames = ctl.get("frames") or []
        if not box or len(frames) < 2:
            results.append({"id": cid, "kind": kind, "pass": False, "reason": "missing box or < 2 frames", "transitions": []})
            continue

        x0, y0, w0, h0 = [int(round(v * scale)) for v in box]
        crops = []
        imgs = []
        for fr in frames:
            im = load_img(fr["image"])
            H, W = im.shape[:2]
            cx0, cy0 = max(0, x0), max(0, y0)
            cx1, cy1 = min(W, x0 + w0), min(H, y0 + h0)
            crops.append(im[cy0:cy1, cx0:cx1])
            imgs.append((fr.get("label", "?"), im, (cx0, cy0, cx1, cy1)))

        ok = True
        reasons = []
        transitions = []
        readout_start = None
        readout_end = None

        if kind == "meter":
            activities = []
            for idx, ((lbl, _, _), cr) in enumerate(zip(imgs, crops)):
                L = C.lum(cr)
                lit_pct = float((L > 85.0).mean() * 100.0) if L.size else 0.0
                mean_lum = float(L.mean()) if L.size else 0.0
                activities.append({"label": lbl, "mean_lum": round(mean_lum, 2), "lit_pct": round(lit_pct, 2)})
            for k in range(len(activities) - 1):
                a0, a1 = activities[k], activities[k + 1]
                lum_up = a1["mean_lum"] > a0["mean_lum"] + 0.5
                lit_up = a1["lit_pct"] > a0["lit_pct"] + 0.5
                step_ok = lum_up or lit_up
                ok &= step_ok
                if not step_ok:
                    reasons.append(f"meter did not rise from {a0['label']} (lum {a0['mean_lum']}) to {a1['label']} (lum {a1['mean_lum']})")
                transitions.append({"from": a0["label"], "to": a1["label"], "lum_delta": round(a1["mean_lum"] - a0["mean_lum"], 2), "lit_delta_pct": round(a1["lit_pct"] - a0["lit_pct"], 2), "pass": step_ok})
        else:
            for k in range(len(crops) - 1):
                c0, c1 = crops[k], crops[k + 1]
                d_arr = np.abs(c1 - c0)
                mean_d = float(d_arr.mean()) if d_arr.size else 0.0
                pct_ch = float((np.max(d_arr, axis=2) > 12.0).mean() * 100.0) if d_arr.size else 0.0
                step_ok = mean_d >= min_diff and pct_ch >= min_pct
                bleed_max = 0.0
                if check_bleed:
                    l0, im0, bx0 = imgs[k]
                    l1, im1, _ = imgs[k + 1]
                    mask = np.ones(im0.shape[:2], dtype=bool)
                    m = int(round(4 * scale))
                    mask[max(0, bx0[1] - m):min(im0.shape[0], bx0[3] + m), max(0, bx0[0] - m):min(im0.shape[1], bx0[2] + m)] = False
                    outside = np.max(np.abs(im1 - im0), axis=2)[mask]
                    bleed_max = float(outside.max()) if outside.size else 0.0
                    if bleed_max > 18.0:
                        step_ok = False
                        reasons.append(f"bleed outside {cid} box ({bleed_max:.1f}/255) on {l0}->{l1}")
                ok &= step_ok
                if not step_ok and not reasons:
                    reasons.append(f"frozen/static between {imgs[k][0]} and {imgs[k + 1][0]} (diff {mean_d:.2f}, changed {pct_ch:.1f}%)")
                transitions.append({"from": imgs[k][0], "to": imgs[k + 1][0], "mean_diff": round(mean_d, 2), "changed_pct": round(pct_ch, 2), "bleed_max": round(bleed_max, 1), "pass": step_ok})

            require_readout = bool(ctl.get("require_readout", spec.get("require_readout", False)))
            if require_readout and kind not in ("button", "toggle", "switch", "pill"):
                fr0, fr1 = frames[0], frames[-1]
                ocr0 = fr0.get("ocr") if isinstance(fr0.get("ocr"), dict) else _ocr_image(
                    fr0["image"] if os.path.isabs(fr0["image"]) else os.path.join(base_dir, fr0["image"])
                )
                ocr1 = fr1.get("ocr") if isinstance(fr1.get("ocr"), dict) else _ocr_image(
                    fr1["image"] if os.path.isabs(fr1["image"]) else os.path.join(base_dir, fr1["image"])
                )
                rbox = ctl.get("readout_box")
                toks0 = _extract_readout_tokens(ocr0, box, imgs[0][1].shape[1], imgs[0][1].shape[0], scale=scale, readout_box=rbox)
                toks1 = _extract_readout_tokens(ocr1, box, imgs[-1][1].shape[1], imgs[-1][1].shape[0], scale=scale, readout_box=rbox)
                readout_start, readout_end = toks0, toks1
                if not toks0 and not toks1:
                    ok = False
                    reasons.append("missing visible numeric readout (every knob/slider must show a live value)")
                elif set(toks0) == set(toks1):
                    ok = False
                    reasons.append(f"numeric readout did not change as control moved ({toks0} -> {toks1})")

        results.append({
            "id": cid,
            "kind": kind,
            "box": box,
            "pass": bool(ok),
            "reason": "; ".join(reasons) if reasons else "active",
            "transitions": transitions,
            "readout_start": readout_start,
            "readout_end": readout_end,
        })

        # Build tile strip for states-sheet.png (each frame + amplified diff between first & last)
        cw = max(48, w0)
        ch = max(48, h0)
        pad = 6
        n_panels = len(crops) + 1
        tw = n_panels * (cw + pad) + pad
        th = ch + 28
        tile = Image.new("RGB", (tw, th), (24, 26, 32))
        dr = ImageDraw.Draw(tile)
        dr.text((pad, 5), f"{cid} [{kind}] {'PASS' if ok else 'FAIL'}", fill=(90, 235, 145) if ok else (255, 95, 95), font=f_font)
        for idx, cr in enumerate(crops):
            cim = Image.fromarray(np.clip(cr, 0, 255).astype(np.uint8)).resize((cw, ch), Image.NEAREST) if cr.size else Image.new("RGB", (cw, ch), (40, 40, 40))
            tile.paste(cim, (pad + idx * (cw + pad), 24))
        # diff heatmap between frame 0 and frame -1
        if crops[0].size and crops[-1].size:
            hm = np.clip(np.abs(crops[-1] - crops[0]) * 4.0, 0, 255).astype(np.uint8)
            dim = Image.fromarray(hm).resize((cw, ch), Image.NEAREST)
            tile.paste(dim, (pad + len(crops) * (cw + pad), 24))
        tiles.append(tile)

    sheet_path = os.path.join(out_dir, "states-sheet.png")
    if tiles:
        W = max(680, max(t.width for t in tiles))
        H = sum(t.height + 6 for t in tiles)
        sheet = Image.new("RGB", (W, H), (14, 15, 18))
        yy = 0
        for t in tiles:
            sheet.paste(t, (0, yy))
            yy += t.height + 6
        all_ok = all(r["pass"] for r in results)
        C.bar(sheet, f"CONTROL STATES  |  {sum(r['pass'] for r in results)}/{len(results)} PASS  |  frames left->right + 4x diff heatmap",
              color=(40, 145, 85) if all_ok else (195, 55, 65)).save(sheet_path)

    passed = bool(results) and all(r["pass"] for r in results)
    out = {"pass": passed, "total": len(results), "passed": sum(r["pass"] for r in results), "results": results, "image": sheet_path if tiles else None}
    json.dump(out, open(os.path.join(out_dir, "states.json"), "w"), indent=1)
    md = [f"# CONTROL STATES: {'PASS' if passed else 'FAIL'} ({out['passed']}/{out['total']})", "", "| control | kind | status | detail |", "|---|---|---|---|"]
    for r in results:
        md.append(f"| `{r['id']}` | {r['kind']} | **{'PASS' if r['pass'] else 'FAIL'}** | {r['reason']} |")
    md += ["", "Contact sheet: `states-sheet.png`", ""]
    open(os.path.join(out_dir, "STATES.md"), "w").write("\n".join(md))
    log(f"[states] {out['passed']}/{out['total']} passed -> {sheet_path if tiles else out_dir}")
    return out


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench states", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True, help="JSON spec listing controls, bounding boxes, and captured frame paths")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = check_states(os.path.abspath(a.spec), os.path.abspath(a.out))
    if not res["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
