"""Shared helpers for the look tools (AIM Benchmark 0.5.0): pictures, ImgTool, Chrome rendering, small maths."""
import json, os, re, shutil, subprocess, tempfile
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
IMGTOOL = os.path.join(ROOT, "bin", "ImgTool")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

def load(path):
    im = Image.open(path).convert("RGB"); return np.asarray(im).astype(np.float32)

def save(arr, path): Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(path)

def lum(a): return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]

def slug(s, n=40):
    s = re.sub(r"[^A-Za-z0-9]+", "-", s.lower()).strip("-"); return s[:n] or "piece"

def hexcol(c): c = [int(max(0, min(255, round(v)))) for v in c[:3]]; return "#%02x%02x%02x" % tuple(c)

def font(size):
    for p in ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try: return ImageFont.truetype(p, size)
        except Exception: pass
    return ImageFont.load_default()

def imgtool(*args):
    r = subprocess.run([IMGTOOL, *args], capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f"ImgTool {args[0]} failed: {r.stderr.strip()}")

def segment(png, work, tol=7, drift=26, minA=6):
    js, lb = os.path.join(work, "segment.json"), os.path.join(work, "labels.u32")
    imgtool("segment", png, js, lb, "--tol", str(tol), "--drift", str(drift), "--min", str(minA))
    d = np.fromfile(lb, dtype=np.uint32); w, h = int(d[0]), int(d[1])
    return json.load(open(js)), d[2:].reshape(h, w)

def ocr(png, work):
    js = os.path.join(work, "ocr.json"); imgtool("ocr", png, js); return json.load(open(js))

def render_svg(svg_path, out_png, w, h, scale):
    """Render an SVG (viewBox in design units w x h) to a PNG at `scale` with headless Chrome (no window)."""
    if not os.path.exists(CHROME): raise RuntimeError("Google Chrome not found: can't re-render the SVG")
    d = tempfile.mkdtemp(prefix="aimlook-")
    html = os.path.join(d, "r.html")
    open(html, "w").write(f'<!doctype html><html><head><style>html,body{{margin:0;padding:0;background:transparent;overflow:hidden}}'
                          f'img{{display:block;width:{w}px;height:{h}px}}</style></head><body><img src="file://{svg_path}"></body></html>')
    r = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
                        f"--force-device-scale-factor={scale}", f"--window-size={int(round(w))},{int(round(h))}",
                        "--default-background-color=00000000", f"--screenshot={out_png}", f"file://{html}"],
                       capture_output=True, text=True, timeout=180)
    shutil.rmtree(d, ignore_errors=True)
    if not os.path.exists(out_png): raise RuntimeError(f"Chrome did not render {svg_path}: {r.stderr[-400:]}")
    return out_png

def poly_mask(points, x0, y0, w, h):
    m = Image.new("L", (w, h), 0); ImageDraw.Draw(m).polygon([(px - x0, py - y0) for px, py in points], fill=1)
    return np.asarray(m, dtype=bool)

def shoelace(p):
    p = np.asarray(p, dtype=float); x, y = p[:, 0], p[:, 1]; return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))

def dp(points, eps):
    """Douglas-Peucker on a closed polygon."""
    P = np.asarray(points, dtype=float)
    if len(P) < 4: return P.tolist()
    def rec(a, b):
        seg = P[a:b + 1]; s, e = P[a], P[b]; d = e - s; L = np.hypot(*d)
        dist = np.abs(d[0] * (seg[:, 1] - s[1]) - d[1] * (seg[:, 0] - s[0])) / L if L > 0 else np.hypot(*(seg - s).T)
        i = int(np.argmax(dist))
        if dist[i] > eps and 0 < i < len(seg) - 1: return rec(a, a + i)[:-1] + rec(a + i, b)
        return [P[a].tolist(), P[b].tolist()]
    far = int(np.argmax(np.hypot(*(P - P[0]).T)))
    out = rec(0, far)[:-1] + rec(far, len(P) - 1)[:-1]
    return out

def smooth_path(pts):
    """Closed Catmull-Rom through the points, written as cubic Beziers (SVG path)."""
    P = np.asarray(pts, dtype=float); n = len(P)
    if n < 3: return ""
    d = f"M{P[0][0]:.2f},{P[0][1]:.2f}"
    for i in range(n):
        p0, p1, p2, p3 = P[i - 1], P[i], P[(i + 1) % n], P[(i + 2) % n]
        c1 = p1 + (p2 - p0) / 6; c2 = p2 - (p3 - p1) / 6
        d += f"C{c1[0]:.2f},{c1[1]:.2f} {c2[0]:.2f},{c2[1]:.2f} {p2[0]:.2f},{p2[1]:.2f}"
    return d + "Z"

def grid(img, step_minor, step_major, scale, color=(255, 255, 255), label=True, alpha=70):
    """Draw a labelled pixel grid (design units) over a PIL image."""
    im = img.convert("RGBA"); ov = Image.new("RGBA", im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(ov); W, H = im.size; f = font(max(10, int(9 * scale)))
    x = 0
    while x * scale < W:
        maj = x % step_major == 0; d.line([(x * scale, 0), (x * scale, H)], fill=color + ((alpha * 2 if maj else alpha // 2),), width=1)
        if maj and label: d.text((x * scale + 2, 2), str(x), fill=(255, 230, 90, 230), font=f)
        x += step_minor
    y = 0
    while y * scale < H:
        maj = y % step_major == 0; d.line([(0, y * scale), (W, y * scale)], fill=color + ((alpha * 2 if maj else alpha // 2),), width=1)
        if maj and label and y: d.text((2, y * scale + 2), str(y), fill=(255, 230, 90, 230), font=f)
        y += step_minor
    return Image.alpha_composite(im, ov).convert("RGB")

def bar(img, text, color=(42, 120, 214)):
    """Label bar on top of a picture (Dane reads these on his phone)."""
    W, H = img.size; s = max(1, W // 1280); out = Image.new("RGB", (W, H + 44 * s), (20, 20, 22)); out.paste(img, (0, 44 * s))
    d = ImageDraw.Draw(out); d.rectangle([0, 0, W, 44 * s - 1], fill=color); d.text((14 * s, 10 * s), text, fill=(255, 255, 255), font=font(22 * s)); return out
