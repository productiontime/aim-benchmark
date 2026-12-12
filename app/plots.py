"""Small PNG chart kit for AIM Benchmark (Pillow only, no matplotlib on this Mac).
Reference = solid blue, candidate = dashed orange, always with a legend. One y-axis per panel."""
from PIL import Image, ImageDraw, ImageFont
import math

SURFACE = (252, 252, 251); INK = (11, 11, 11); INK2 = (82, 81, 78); GRID = (226, 225, 221)
REF = (42, 120, 214); CAND = (235, 104, 52); EXTRA = [(27, 175, 122), (237, 161, 0), (98, 80, 214), (232, 123, 164)]
NEG = (42, 120, 214); POS = (227, 73, 72); MID = (240, 239, 236)

def _font(size):
    for p in ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf"):
        try: return ImageFont.truetype(p, size)
        except Exception: pass
    return ImageFont.load_default()

F = {s: _font(s) for s in (11, 12, 13, 15, 18)}

def _fmt_hz(f):
    return f"{f/1000:g}k" if f >= 1000 else f"{f:g}"

def nice_ticks(lo, hi, n=5):
    if hi <= lo: hi = lo + 1
    raw = (hi - lo) / n; mag = 10 ** math.floor(math.log10(raw)); step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=raw)
    t = math.ceil(lo / step) * step; out = []
    while t <= hi + 1e-9: out.append(round(t, 10)); t += step
    return out

class Panel:
    """One chart panel. series: list of dict(x, y, color, dash, label, width)."""
    def __init__(s, title, xlabel="", ylabel="", logx=False, xlim=None, ylim=None, xticks=None):
        s.title, s.xlabel, s.ylabel, s.logx, s.xlim, s.ylim, s.xticks = title, xlabel, ylabel, logx, xlim, ylim, xticks
        s.series = []; s.notes = []
    def line(s, x, y, color=REF, dash=False, label=None, width=2, marker=False):
        pts = [(float(a), float(b)) for a, b in zip(x, y) if b is not None and a is not None and math.isfinite(b) and (not s.logx or a > 0)]
        s.series.append(dict(pts=pts, color=color, dash=dash, label=label, width=width, marker=marker))
    def note(s, text): s.notes.append(text)

    def draw(s, img, box):
        d = ImageDraw.Draw(img); x0, y0, x1, y1 = box
        d.text((x0 + 6, y0 + 4), s.title, fill=INK, font=F[13])
        L, T, R, B = x0 + 52, y0 + 26, x1 - 12, y1 - 34
        allp = [p for se in s.series for p in se["pts"]]
        if not allp:
            d.text((L + 10, T + 20), "no data", fill=INK2, font=F[12]); return
        xs = [p[0] for p in allp]; ys = [p[1] for p in allp]
        xl = s.xlim or (min(xs), max(xs)); yl = s.ylim or (min(ys), max(ys))
        if yl[1] - yl[0] < 1e-9: yl = (yl[0] - 1, yl[1] + 1)
        if not s.ylim: pad = 0.06 * (yl[1] - yl[0]); yl = (yl[0] - pad, yl[1] + pad)
        def X(v):
            if s.logx: return L + (math.log10(v) - math.log10(xl[0])) / (math.log10(xl[1]) - math.log10(xl[0])) * (R - L)
            return L + (v - xl[0]) / (xl[1] - xl[0] or 1) * (R - L)
        def Y(v): return B - (min(max(v, yl[0]), yl[1]) - yl[0]) / (yl[1] - yl[0]) * (B - T)
        for t in nice_ticks(*yl):
            if yl[0] <= t <= yl[1]:
                d.line([(L, Y(t)), (R, Y(t))], fill=GRID, width=1); d.text((x0 + 4, Y(t) - 7), f"{t:g}", fill=INK2, font=F[11])
        xt = s.xticks or ([f for f in (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000) if xl[0] <= f <= xl[1]] if s.logx else nice_ticks(*xl))
        for t in xt:
            if xl[0] <= t <= xl[1]:
                d.line([(X(t), T), (X(t), B)], fill=GRID, width=1)
                lab = _fmt_hz(t) if s.logx else f"{t:g}"; d.text((X(t) - 8, B + 4), lab, fill=INK2, font=F[11])
        d.line([(L, B), (R, B)], fill=INK2, width=1)
        if s.xlabel: d.text(((L + R) / 2 - 20, B + 18), s.xlabel, fill=INK2, font=F[11])
        if s.ylabel: d.text((L + 4, T - 2), s.ylabel, fill=INK2, font=F[11])
        for se in s.series:
            P = [(X(a), Y(b)) for a, b in se["pts"] if xl[0] <= a <= xl[1]]
            if len(P) == 1 or se["marker"]:
                for p in P: d.ellipse([p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4], fill=se["color"], outline=SURFACE, width=2)
            if len(P) > 1:
                if se["dash"]:
                    acc = 0.0
                    for a, b in zip(P, P[1:]):
                        seg = math.dist(a, b); n = max(1, int(seg / 3))
                        for k in range(n):
                            if int((acc + k * seg / n) / 7) % 2 == 0:
                                pa = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                                pb = (a[0] + (b[0] - a[0]) * (k + 1) / n, a[1] + (b[1] - a[1]) * (k + 1) / n)
                                d.line([pa, pb], fill=se["color"], width=se["width"])
                        acc += seg
                else: d.line(P, fill=se["color"], width=se["width"], joint="curve")
        ly = T + 2
        seen = set()
        for se in s.series:
            if se["label"] and se["label"] not in seen:
                seen.add(se["label"]); tw = d.textlength(se["label"], font=F[11])
                d.line([(R - tw - 30, ly + 7), (R - tw - 10, ly + 7)], fill=se["color"], width=3 if not se["dash"] else 2)
                d.text((R - tw - 6, ly), se["label"], fill=INK, font=F[11]); ly += 15
        for i, n in enumerate(s.notes): d.text((L + 6, B - 16 - 14 * i), n, fill=INK2, font=F[11])

def figure(path, panels, cols, title, pw=420, ph=260, subtitle=""):
    rows = math.ceil(len(panels) / cols); W = cols * pw + 20; H = rows * ph + 64
    img = Image.new("RGB", (W, H), SURFACE); d = ImageDraw.Draw(img)
    d.text((14, 10), title, fill=INK, font=F[18])
    if subtitle: d.text((14, 36), subtitle, fill=INK2, font=F[12])
    for i, p in enumerate(panels):
        r, c = divmod(i, cols); p.draw(img, (10 + c * pw, 58 + r * ph, 10 + (c + 1) * pw, 58 + (r + 1) * ph))
    img.save(path)

def heatmaps(path, title, maps, subtitle="", cell=46, limit=10.0):
    """maps: list of dict(title, rows(labels), cols(labels), values[r][c] (None = below floor)). Diverging, grey = 0."""
    blocks = []
    for m in maps: blocks.append((len(m["cols"]) * cell + 70, len(m["rows"]) * cell + 46))
    cols = 2; W = 20 + cols * max(b[0] for b in blocks) + 20; rows = math.ceil(len(maps) / cols)
    bh = max(b[1] for b in blocks); H = 70 + rows * bh + 40
    img = Image.new("RGB", (W, H), SURFACE); d = ImageDraw.Draw(img)
    d.text((14, 10), title, fill=INK, font=F[18]); d.text((14, 36), subtitle, fill=INK2, font=F[12])
    bw = max(b[0] for b in blocks)
    def col(v):
        if v is None: return (255, 255, 255)
        t = max(-1, min(1, v / limit)); c = POS if t > 0 else NEG; a = abs(t)
        return tuple(int(MID[i] + (c[i] - MID[i]) * a) for i in range(3))
    for i, m in enumerate(maps):
        r, c = divmod(i, cols); ox = 14 + c * bw; oy = 62 + r * bh
        d.text((ox, oy), m["title"], fill=INK, font=F[13])
        for ci, cl in enumerate(m["cols"]): d.text((ox + 60 + ci * cell + 4, oy + 18), str(cl), fill=INK2, font=F[11])
        for ri, rl in enumerate(m["rows"]):
            d.text((ox, oy + 36 + ri * cell + cell / 2 - 7), str(rl), fill=INK2, font=F[11])
            for ci in range(len(m["cols"])):
                v = m["values"][ri][ci]; x = ox + 60 + ci * cell; y = oy + 36 + ri * cell
                d.rectangle([x, y, x + cell - 2, y + cell - 2], fill=col(v), outline=GRID if v is None else None)
                txt = "-" if v is None else f"{v:+.0f}" if abs(v) >= 9.5 else f"{v:+.1f}"
                d.text((x + 8, y + cell / 2 - 8), txt, fill=INK if v is None or abs(v) < 0.7 * limit else (255, 255, 255), font=F[12])
    d.text((14, H - 26), f"cell = candidate minus reference (dB). Red = candidate higher, blue = lower, '-' = both below the floor (measurement floor or --min-dbc, default -120 dBc). Colour full at +/-{limit:g} dB.", fill=INK2, font=F[11])
    img.save(path)
