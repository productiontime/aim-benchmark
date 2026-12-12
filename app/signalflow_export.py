"""aim-bench export-signalflow --chain <fitted-chain.json> --out <signal_flow.json> [--name "Fitted Chain"]

Converts an AIM Benchmark fitted-chain.json into Plugin UI Maker 2.3.0's native Signal Flow graph schema
({ version: 1, oversampling: 1, bpm: 120, nodes, edges }) so fitted EQ, saturation, dynamics, delay, and polarity
blocks load cleanly into Signal Flow + Lab without manual re-wiring.
"""
import argparse, json, os, sys


def chain_to_signalflow(chain, name="AIM Fitted Chain", bpm=120):
    blocks = chain.get("blocks") or []
    nodes = [
        {"id": "in_1", "type": "input", "name": "Input", "x": 60, "y": 140, "bypass": False, "params": {"gain": 0, "mix": 100}},
    ]
    dsp_nodes = []
    idx = 0

    def add_node(ntype, nname, params):
        nonlocal idx
        idx += 1
        x = 60 + idx * 240
        dsp_nodes.append({"id": f"n_{idx}_{ntype}", "type": ntype, "name": nname, "x": x, "y": 140, "bypass": False, "params": params})

    # Group shelf/bell filters into a Parametric EQ (up to 4 bands), emitting other blocks cleanly in order
    eq_bands = []
    def flush_eq():
        if not eq_bands:
            return
        # Sort by frequency low -> high across the 4 parametric_eq slots (b1..b4)
        sorted_b = sorted(eq_bands, key=lambda b: float(b.get("freq", 1000)))
        params = {"b1Freq": 80, "b1Gain": 0, "b2Freq": 450, "b2Gain": 0, "b2Q": 1.2, "b3Freq": 2400, "b3Gain": 0, "b3Q": 1.2, "b4Freq": 9000, "b4Gain": 0, "bypass": 0}
        slots = [b for b in sorted_b[:4]]
        for s_i, b in enumerate(slots, 1):
            params[f"b{s_i}Freq"] = round(float(b.get("freq", 1000)), 1)
            params[f"b{s_i}Gain"] = round(float(b.get("gain_db", 0)), 2)
            if s_i in (2, 3):
                params[f"b{s_i}Q"] = round(float(b.get("q", 1.0)), 2)
        add_node("parametric_eq", f"{name} EQ", params)
        eq_bands.clear()

    for b in blocks:
        t = b.get("type", "")
        if t in ("lowshelf", "bell", "highshelf") and len(eq_bands) < 4:
            eq_bands.append(b)
            continue
        flush_eq()
        if t in ("highpass", "lowpass", "bandpass", "notch"):
            mode_map = {"lowpass": 0, "highpass": 1, "bandpass": 2, "notch": 3}
            add_node("filter", f"{t.title()}", {"type": mode_map[t], "cutoff": round(float(b.get("freq", 1000)), 1), "res": round(float(b.get("q", 0.707)), 2), "drive": 0, "bypass": 0})
        elif t in ("saturate", "tanh"):
            drive_db = float(b.get("drive_db", 0.0))
            pct = max(0.0, min(100.0, drive_db * 4.0 + (20.0 if b.get("table") else 0.0)))
            add_node("saturation", "Saturation", {"drive": round(pct, 1), "tone": 6000, "output": round(float(b.get("out_db", 0.0)), 2), "mix": round(float(b.get("mix", 1.0)) * 100.0, 1), "bypass": 0})
        elif t == "comp":
            add_node("compressor", "Compressor", {
                "threshold": round(float(b.get("threshold_db", -18)), 1),
                "ratio": round(float(b.get("ratio", 4)), 2),
                "attack": round(float(b.get("attack_ms", 10)), 2),
                "release": round(float(b.get("release_ms", 150)), 1),
                "makeup": round(float(b.get("makeup_db", 0)), 2),
                "mode": 2,
                "mix": round(float(b.get("mix", 1.0)) * 100.0, 1),
                "bypass": 0,
            })
        elif t == "gate":
            add_node("gate", "Gate", {
                "threshold": round(float(b.get("threshold_db", -45)), 1),
                "attack": round(float(b.get("attack_ms", 1)), 2),
                "release": round(float(b.get("release_ms", 150)), 1),
                "range": round(-abs(float(b.get("range_db", 60))), 1),
                "bypass": 0,
            })
        elif t == "gain":
            add_node("gain", "Gain Trim", {"gain": round(float(b.get("db", 0)), 2), "pan": 0, "phase": 0, "bypass": 0})
        elif t == "delay":
            add_node("delay_line", "Delay Line", {"delayMs": round(float(b.get("ms", 0)), 2), "samples": int(round(float(b.get("samples", 0)))), "bypass": 0})
        elif t == "polarity":
            add_node("polarity_flip", "Polarity", {"flipL": 1 if float(b.get("left", 1)) < 0 else 0, "flipR": 1 if float(b.get("right", 1)) < 0 else 0, "bypass": 0})

    flush_eq()
    nodes.extend(dsp_nodes)
    nodes.append({"id": "out_1", "type": "output", "name": "Output", "x": 60 + (idx + 1) * 240, "y": 140, "bypass": False, "params": {"gain": 0, "ceiling": -0.3, "mix": 100}})

    edges = []
    for k in range(len(nodes) - 1):
        edges.append({"id": f"e{k + 1}", "fromNode": nodes[k]["id"], "fromPort": "out", "toNode": nodes[k + 1]["id"], "toPort": "in"})

    return {
        "version": 1,
        "name": name,
        "oversampling": 1,
        "bpm": bpm,
        "sourceChain": chain,
        "nodes": nodes,
        "edges": edges,
    }


def main(argv):
    ap = argparse.ArgumentParser(prog="aim-bench export-signalflow", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chain", required=True, help="fitted-chain.json path")
    ap.add_argument("--out", required=True, help="output signal_flow.json path")
    ap.add_argument("--name", default="AIM Fitted Chain")
    ap.add_argument("--bpm", type=float, default=120.0)
    a = ap.parse_args(argv)
    chain = json.load(open(a.chain))
    sf = chain_to_signalflow(chain, name=a.name, bpm=a.bpm)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    json.dump(sf, open(a.out, "w"), indent=1)
    print(f"[export-signalflow] wrote {len(sf['nodes'])} nodes -> {a.out}")
