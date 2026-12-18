"""aim-bench report-html --dir <run-dir> [--out <report.html>]

Builds a single self-contained offline HTML report (report.html) alongside bench.json & PNGs:
- Synchronized Web Audio Reference A / Before / Candidate B listener (`ab_player` standard: keys 1-N, drag-to-loop waveform, 5-band T-S & spectral table)
- Summary KPI cards (differences, latency, nulls, layout/shape/sweep scores)
- Visual Plot Gallery + searchable differences table
"""
import argparse, html, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def write_report_html(run_dir, out_path=None):
    sys.path.insert(0, HERE)
    import ab_player as ABP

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

    title = "AIM Benchmark Report"
    badge = "AIM BENCH"
    subtitle = run_dir
    cards = []

    if bench:
        s = bench.get("summary") or {}
        names = bench.get("names") or {}
        title = f"{names.get('ref', 'Reference')}" + (f" vs {names.get('cand')}" if names.get("cand") else "")
        badge = f"AIM {bench.get('bench', '0.12')}"
        subtitle = f"{bench.get('time', '')} · Threshold {s.get('threshold_db', 1.0)} dB · Rate {(bench.get('config') or {}).get('rate', 48000)} Hz"
        n_diff = s.get("differences_over_threshold", 0)
        col = "var(--success)" if n_diff == 0 else "var(--error)"
        cards.append(f"<div class='kpi-card'><div class='lbl'>Sound Differences</div><div class='val' style='color:{col}'>{n_diff}</div></div>")
        cards.append(f"<div class='kpi-card'><div class='lbl'>Latency (Ref / Cand)</div><div class='val'>{s.get('ref_latency_samples', '-')} / {s.get('cand_latency_samples', '-')} smp</div></div>")
        mu = (s.get("cand_vs_ref_null_db") or {}).get("music") or {}
        if mu:
            cards.append(f"<div class='kpi-card'><div class='lbl'>Music Null (Gain Matched)</div><div class='val'>{mu.get('gain_matched', '-')} dB</div></div>")

    if layout_j:
        cards.append(f"<div class='kpi-card'><div class='lbl'>Layout Audit</div><div class='val'>{layout_j['score']} / 100</div></div>")
    if shape_j:
        cards.append(f"<div class='kpi-card'><div class='lbl'>SHAPE Match</div><div class='val'>{shape_j['score']} / 100</div></div>")
    if sweep_j:
        cards.append(f"<div class='kpi-card'><div class='lbl'>Sweep ({html.escape(sweep_j['param'])})</div><div class='val'>{'PASS' if sweep_j['all_within'] else 'GAP @ ' + str(sweep_j['worst']['ref_val'])}</div></div>")
    if mod_j and mod_j.get("ref"):
        r = mod_j["ref"]
        cards.append(f"<div class='kpi-card'><div class='lbl'>Modulator LFO</div><div class='val'>{r['lfo_rate_hz']} Hz ({html.escape(str(r['shape']))})</div></div>")
    if gate_j:
        cards.append(f"<div class='kpi-card'><div class='lbl'>Gate</div><div class='val'>{html.escape(str(gate_j['gate']))}</div></div>")

    track_specs = ABP._collect_run_dir_tracks(run_dir)
    if track_specs:
        ab_data = ABP.build_ab_payload_from_tracks(track_specs, level_match_db=-20.0, max_seconds=15.0)
    else:
        ab_data = {"xovers_hz": [], "band_labels": [], "duration_s": 0.0, "loops": [], "tracks": []}

    pngs = sorted(f for f in os.listdir(run_dir) if f.lower().endswith(".png"))
    plots_html = "".join(
        f"<div class='plot-card'><div>{html.escape(fn)}</div><img src='{html.escape(fn)}' alt='{html.escape(fn)}'></div>"
        for fn in pngs
    ) or "<p class='c-muted' style='margin:0'>No PNG plots found in this folder.</p>"

    diffs = (bench or {}).get("differences") or []
    diffs_html = ""
    if diffs:
        rows_html = "".join(
            f"<tr><td><code>{html.escape(str(d.get('key')))}</code></td>"
            f"<td class='num'>{html.escape(str(d.get('ref')))}</td>"
            f"<td class='num'>{html.escape(str(d.get('cand')))}</td>"
            f"<td class='num'><b>{html.escape(str(d.get('diff')))}</b> {html.escape(str(d.get('unit', '')))}</td>"
            f"<td>{html.escape(str(d.get('note', '')))}</td></tr>"
            for d in diffs[:200]
        )
        diffs_html = f"""
        <div class='panel'>
          <div class='t-row'>
            <h2>Measured Differences ({len(diffs)})</h2>
            <input id='diff-q' class='search' placeholder='Filter differences (harmonics, linear, H3...)'>
          </div>
          <div class='tbl-wrap'>
            <table id='diff-tbl'>
              <thead><tr><th>Metric</th><th class='num'>Ref</th><th class='num'>Cand</th><th class='num'>Diff</th><th>Note</th></tr></thead>
              <tbody>{rows_html}</tbody>
            </table>
          </div>
        </div>"""

    extra_parts = []
    if cards:
        extra_parts.append(f"<div class='kpi-cards'>{''.join(cards)}</div>")
    extra_parts.append(f"<div class='panel'><h2>Visual Plots &amp; Diagnostics</h2><div class='plots'>{plots_html}</div></div>")
    if diffs_html:
        extra_parts.append(diffs_html)

    page = ABP.render_ab_player_html(
        ab_data,
        title=title,
        badge=badge,
        subtitle=subtitle,
        extra_sections_html="\n".join(extra_parts),
    )
    open(out_path, "w").write(page)
    return out_path


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench report-html", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True, help="AIM Benchmark output folder")
    ap.add_argument("--out", help="optional output HTML path (defaults to <dir>/report.html)")
    a = ap.parse_args(argv)
    p = write_report_html(a.dir, a.out)
    print(f"[report-html] wrote {p}")
