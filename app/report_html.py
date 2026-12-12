"""aim-bench report-html --dir <run-dir> [--out <report.html>]

Builds a single self-contained offline HTML report (report.html) alongside bench.json & PNGs:
- Summary KPI cards (differences, latency, nulls, layout/shape/sweep scores)
- Synchronized Reference A / Candidate B / Bypass audio player for instant ear-checking
- Plot gallery + optional split comparison viewer
- Filterable differences table
"""
import argparse, html, json, os, sys

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: dark; --bg: #111318; --card: #1a1d24; --line: #2a2f3a; --text: #ebedf2; --muted: #939aa8; --gold: #f5b445; --cyan: #4fc3f7; --ok: #4ade80; --err: #ff6b78; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 24px; background: var(--bg); color: var(--text); font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Inter", sans-serif; max-width: 1280px; margin-inline: auto; }}
  h1 {{ margin: 0 0 6px; font-size: 22px; }}
  h2 {{ margin: 26px 0 10px; font-size: 16px; color: var(--gold); }}
  .sub {{ color: var(--muted); font-size: 13px; margin-bottom: 18px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; }}
  .card {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; }}
  .card .lbl {{ font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }}
  .card .val {{ font-size: 20px; font-weight: 700; margin-top: 4px; }}
  .ab-box {{ background: var(--card); border: 1px solid #3c3624; border-radius: 12px; padding: 14px 16px; margin-top: 16px; display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }}
  .segs {{ display: inline-flex; border-radius: 8px; overflow: hidden; border: 1px solid var(--line); }}
  .seg {{ background: #232732; color: #d8dce6; border: 0; padding: 7px 14px; cursor: pointer; font-weight: 600; }}
  .seg.on {{ background: var(--gold); color: #161206; }}
  .btn {{ background: #252934; border: 1px solid var(--line); color: var(--text); border-radius: 8px; padding: 7px 14px; cursor: pointer; font-weight: 600; }}
  .btn:hover {{ border-color: var(--gold); }}
  .plots {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 12px; }}
  .plot-card {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }}
  .plot-card div {{ padding: 8px 12px; font-size: 12px; color: var(--muted); border-bottom: 1px solid var(--line); }}
  .plot-card img {{ width: 100%; display: block; }}
  table {{ width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; font-size: 12.5px; }}
  th, td {{ padding: 7px 10px; border-bottom: 1px solid var(--line); text-align: left; }}
  th {{ background: #151820; color: var(--muted); font-size: 11px; text-transform: uppercase; }}
  .search {{ width: 280px; background: #151820; border: 1px solid var(--line); color: var(--text); border-radius: 8px; padding: 6px 10px; margin-bottom: 8px; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }}
  .pill.ok {{ background: rgba(74,222,128,0.14); color: var(--ok); }}
  .pill.err {{ background: rgba(255,107,120,0.16); color: var(--err); }}
</style>
</head>
<body>
  <h1>{title}</h1>
  <div class="sub">{subtitle}</div>
  <div class="cards">{cards}</div>
  {ab_html}
  <h2>Visual Plots & Diagnostics</h2>
  <div class="plots">{plots_html}</div>
  {diffs_html}
<script>
(function() {{
  const aBtn = document.getElementById('ab-a'), bBtn = document.getElementById('ab-b'), pBtn = document.getElementById('ab-play');
  const audA = document.getElementById('aud-a'), audB = document.getElementById('aud-b'), st = document.getElementById('ab-status');
  if (aBtn && audA) {{
    let mode = 'a', playing = false;
    function syncVolumes() {{
      audA.muted = (mode !== 'a');
      if (audB) audB.muted = (mode !== 'b');
      aBtn.classList.toggle('on', mode === 'a');
      if (bBtn) bBtn.classList.toggle('on', mode === 'b');
      if (st) st.textContent = (playing ? 'Playing ' : 'Ready: ') + (mode === 'a' ? 'Reference A' : 'Candidate B');
    }}
    aBtn.onclick = () => {{ mode = 'a'; syncVolumes(); }};
    if (bBtn) bBtn.onclick = () => {{ mode = 'b'; if (audB) audB.currentTime = audA.currentTime; syncVolumes(); }};
    pBtn.onclick = () => {{
      playing = !playing;
      pBtn.textContent = playing ? '⏸ Pause' : '▶ Listen A / B';
      if (playing) {{
        audA.play().catch(() => {{}});
        if (audB) {{ audB.currentTime = audA.currentTime; audB.play().catch(() => {{}}); }}
      }} else {{
        audA.pause();
        if (audB) audB.pause();
      }}
      syncVolumes();
    }};
    syncVolumes();
  }}
  const q = document.getElementById('diff-q');
  if (q) {{
    q.oninput = () => {{
      const s = q.value.toLowerCase();
      document.querySelectorAll('#diff-tbl tbody tr').forEach(tr => {{
        tr.style.display = tr.textContent.toLowerCase().includes(s) ? '' : 'none';
      }});
    }};
  }}
}})();
</script>
</body>
</html>
"""


def write_report_html(run_dir, out_path=None):
    run_dir = os.path.abspath(run_dir)
    out_path = os.path.abspath(out_path or os.path.join(run_dir, "report.html"))

    def load_if(name):
        p = os.path.join(run_dir, name)
        return json.load(open(p)) if os.path.exists(p) else None

    bench = load_if("bench.json")
    layout_j = load_if("layout-audit.json")
    shape_j = load_if("shape.json")
    sweep_j = load_if("sweep.json")
    mod_j = load_if("mod.json")
    gate_j = load_if("gate.json")

    title = "AIM Benchmark 0.10.0 Report"
    subtitle = run_dir
    cards = []

    if bench:
        s = bench.get("summary") or {}
        names = bench.get("names") or {}
        title = f"AIM Benchmark {bench.get('bench', '0.10.0')}: {names.get('ref', 'ref')}" + (f" vs {names.get('cand')}" if names.get("cand") else "")
        subtitle = f"{bench.get('time', '')}  |  Threshold: {s.get('threshold_db', 1.0)} dB  |  Rate: {(bench.get('config') or {}).get('rate', 48000)} Hz"
        n_diff = s.get("differences_over_threshold", 0)
        cards.append(f"<div class='card'><div class='lbl'>Sound Differences</div><div class='val' style='color:{'var(--ok)' if n_diff == 0 else 'var(--err)'}'>{n_diff}</div></div>")
        cards.append(f"<div class='card'><div class='lbl'>Latency (Ref / Cand)</div><div class='val'>{s.get('ref_latency_samples', '-')} / {s.get('cand_latency_samples', '-')} smp</div></div>")
        mu = (s.get("cand_vs_ref_null_db") or {}).get("music") or {}
        if mu:
            cards.append(f"<div class='card'><div class='lbl'>Music Null (Gain Matched)</div><div class='val'>{mu.get('gain_matched', '-')} dB</div></div>")

    if layout_j:
        cards.append(f"<div class='card'><div class='lbl'>Layout Audit</div><div class='val'>{layout_j['score']} / 100</div></div>")
    if shape_j:
        cards.append(f"<div class='card'><div class='lbl'>SHAPE Match</div><div class='val'>{shape_j['score']} / 100</div></div>")
    if sweep_j:
        cards.append(f"<div class='card'><div class='lbl'>Parameter Sweep ({html.escape(sweep_j['param'])})</div><div class='val'>{'PASS' if sweep_j['all_within'] else 'GAP @ ' + str(sweep_j['worst']['ref_val'])}</div></div>")
    if mod_j and mod_j.get("ref"):
        r = mod_j["ref"]
        cards.append(f"<div class='card'><div class='lbl'>Modulator LFO</div><div class='val'>{r['lfo_rate_hz']} Hz ({r['shape']})</div></div>")
    if gate_j:
        cards.append(f"<div class='card'><div class='lbl'>Gate</div><div class='val'>{gate_j['gate']}</div></div>")

    # Synchronized A/B Ear-Check player
    ref_wav = next((p for p in ("ref/music_t1.wav", "music_ref.wav") if os.path.exists(os.path.join(run_dir, p))), None)
    cand_wav = next((p for p in ("cand/music_t1.wav", "music_cand.wav") if os.path.exists(os.path.join(run_dir, p))), None)
    ab_html = ""
    if ref_wav:
        cand_btn = "<button id='ab-b' class='seg'>Candidate B</button>" if cand_wav else ""
        cand_tag = f"<audio id='aud-b' src='{html.escape(cand_wav)}' loop preload='auto'></audio>" if cand_wav else ""
        ab_html = f"""
        <div class='ab-box'>
          <b>Ear Check (Use Your Ears):</b>
          <button id='ab-play' class='btn'>▶ Listen A / B</button>
          <div class='segs'><button id='ab-a' class='seg on'>Reference A</button>{cand_btn}</div>
          <span id='ab-status' style='color:var(--muted);font-size:12.5px'></span>
          <audio id='aud-a' src='{html.escape(ref_wav)}' loop preload='auto'></audio>
          {cand_tag}
        </div>"""

    # Collect PNG plots in run_dir
    pngs = sorted(f for f in os.listdir(run_dir) if f.lower().endswith(".png"))
    plots_html = "".join(
        f"<div class='plot-card'><div>{html.escape(fn)}</div><img src='{html.escape(fn)}' alt='{html.escape(fn)}'></div>"
        for fn in pngs
    ) or "<p style='color:var(--muted)'>No PNG plots found in this folder.</p>"

    # Differences table
    diffs = (bench or {}).get("differences") or []
    diffs_html = ""
    if diffs:
        rows_html = "".join(
            f"<tr><td><code>{html.escape(str(d.get('key')))}</code></td><td>{html.escape(str(d.get('ref')))}</td><td>{html.escape(str(d.get('cand')))}</td><td><b>{html.escape(str(d.get('diff')))}</b> {html.escape(str(d.get('unit', '')))}</td><td>{html.escape(str(d.get('note', '')))}</td></tr>"
            for d in diffs[:200]
        )
        diffs_html = f"""
        <h2>Differences ({len(diffs)})</h2>
        <input id='diff-q' class='search' placeholder='Filter differences (e.g. harmonics, linear, H3)...'>
        <table id='diff-tbl'><thead><tr><th>Metric</th><th>Ref</th><th>Cand</th><th>Diff</th><th>Note</th></tr></thead><tbody>{rows_html}</tbody></table>"""

    page = TEMPLATE.format(
        title=html.escape(title),
        subtitle=html.escape(subtitle),
        cards="".join(cards),
        ab_html=ab_html,
        plots_html=plots_html,
        diffs_html=diffs_html,
    )
    with open(out_path, "w", encoding="utf-8") as report:
        report.write(page)
    return out_path


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench report-html", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True, help="AIM Benchmark output folder")
    ap.add_argument("--out", help="optional output HTML path (defaults to <dir>/report.html)")
    a = ap.parse_args(argv)
    p = write_report_html(a.dir, a.out)
    print(f"[report-html] wrote {p}")
