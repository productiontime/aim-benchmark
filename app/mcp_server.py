#!/usr/bin/env python3
"""AIM Benchmark 0.14.2 — Zero-Dependency Stdio MCP Server.

Exposes AIM Benchmark's audio, perceptual, anti-aliasing, A/B player, study, gate, and UI
audits as typed Model Context Protocol (MCP) tools over stdio for Antigravity, Claude Code,
Codex, and local agents.

Zero third-party packages required (pure Python stdlib JSON-RPC 2.0).
Supports both newline-delimited JSON-RPC (MCP 2024-11-05+ stdio) and Content-Length framing.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "bench.py")
VERSION = "0.14.2"

TOOLS = [
    {
        "name": "aim_doctor",
        "description": "Standalone Plugin Doctor baseline audit: unity gain, linear flatness, harmonics, self-noise, DC offset, Auto-Gain lock, and optional per-module toggle probe.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device": {"type": "string", "description": "plugin:/path.vst3, path.vst3/.component, or builtin:identity"},
                "out": {"type": "string", "description": "Optional output folder (temp dir used if omitted)"},
                "mode": {"type": "string", "enum": ["clean-init", "character-allowed"], "default": "clean-init"},
                "probe_modules": {"type": "boolean", "default": False},
                "sets": {"type": "array", "items": {"type": "string"}, "description": "Param overrides like Name=0.5"},
                "texts": {"type": "array", "items": {"type": "string"}, "description": "Text overrides like Mode=Hard"},
            },
            "required": ["device"],
        },
    },
    {
        "name": "aim_aliasing",
        "description": "Audit high-frequency folded aliasing (5 kHz, 10 kHz, 19+20 kHz CCIF), Oversampling + ALIAS SHIFT presence, OFF-by-default delay, and latency parity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device": {"type": "string", "description": "plugin:/path.vst3, path.vst3/.component, or builtin:*"},
                "out": {"type": "string"},
                "source": {"type": "string", "description": "Optional plugin Source/ directory"},
                "sets": {"type": "array", "items": {"type": "string"}},
                "texts": {"type": "array", "items": {"type": "string"}},
                "max_alias_dbc": {"type": "number", "default": -70.0},
            },
            "required": ["device"],
        },
    },
    {
        "name": "aim_perceptual",
        "description": "Native 24-Bark-band perceptual audibility audit with 3 modes: 'fixed' (loudest active-window NCC + sinc sub-sample alignment), 'warp' (time-varying vocal alignment tracking), and 'joins' (time-shift-invariant click, crossfade phase-dip, and timbre-jump detector at cut points).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Reference WAV path (required for fixed and warp modes; optional lag telemetry for joins mode)"},
                "cand": {"type": "string", "description": "Candidate WAV path"},
                "out": {"type": "string"},
                "mode": {"type": "string", "enum": ["fixed", "warp", "joins"], "default": "fixed"},
                "cuts": {"type": "string", "description": "Path to JSON/CSV/TXT cut list or comma-separated seconds (required for joins mode)"},
                "max_lag_ms": {"type": "number", "default": 150.0, "description": "Max alignment lag search in ms (default: 250 fixed, 150 warp)"},
                "align": {"type": "boolean", "default": True},
                "max_seconds": {"type": "number", "default": 30.0},
            },
            "required": ["cand"],
        },
    },
    {
        "name": "aim_ab_player",
        "description": "Build the standardized 100% offline interactive HTML A/B Match Player (1-9 crossfade hotkeys, drag-to-loop waveform canvas, live 5-band spectral + T-S table).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tracks": {"type": "array", "items": {"type": "string"}, "description": 'Track specs "Label=/path.wav"'},
                "dir": {"type": "string", "description": "Optional AIM Benchmark run folder to auto-collect ref/cand/dry WAVs"},
                "out": {"type": "string", "description": "Output HTML path"},
                "title": {"type": "string", "default": "AIM Benchmark — A/B Match Listener"},
                "badge": {"type": "string", "default": "AIM A/B"},
                "metrics": {"type": "string", "description": "Optional precomputed ab_metrics.json"},
                "xovers": {"type": "string", "description": "Comma-separated 4 crossover frequencies in Hz"},
                "level_match_db": {"type": "number", "default": -20.0},
                "max_seconds": {"type": "number", "default": 15.0},
                "write_metrics": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "aim_run",
        "description": "Full PluginDoctor-style technical comparison (response, phase, group delay, H2-H9, THD+N, IMD, multitone, dynamics, stereo, music null) between ref and cand.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "cand": {"type": "string"},
                "out": {"type": "string"},
                "threshold": {"type": "number", "default": 1.0},
                "rate": {"type": "integer"},
                "ref_sets": {"type": "array", "items": {"type": "string"}},
                "cand_sets": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["ref", "cand"],
        },
    },
    {
        "name": "aim_study",
        "description": "Run a full recreation study (measure + optional --look + code evidence map + MATCH-1 score history).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "cand": {"type": "string"},
                "out": {"type": "string"},
                "label": {"type": "string", "default": "mcp-run"},
                "look": {"type": "boolean", "default": False},
            },
            "required": ["ref", "cand", "out"],
        },
    },
    {
        "name": "aim_gate_new",
        "description": "Create a starter REQUIREMENTS.json pre-wired with base-level UI, EQ, preset, gear, spectrum, value-formatting, audio-baseline, audio-aliasing, and host checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "product": {"type": "string"},
                "out": {"type": "string"},
                "profile": {"type": "string", "enum": ["general", "compressor", "eq"], "default": "general"},
                "source": {"type": "string"},
                "bundle": {"type": "string"},
                "pictures": {"type": "string"},
                "layout": {"type": "string"},
                "ref_pictures": {"type": "string"},
                "ref_inventory": {"type": "string"},
            },
            "required": ["product", "out"],
        },
    },
    {
        "name": "aim_gate_run",
        "description": "Execute a product's REQUIREMENTS.json install gate and produce gate.json + GATE.md.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "requirements": {"type": "string"},
                "out": {"type": "string"},
                "only": {"type": "string"},
            },
            "required": ["requirements"],
        },
    },
    {
        "name": "aim_gate_verify",
        "description": "Verify whether a specific plugin bundle holds a fresh PASS receipt for REQUIREMENTS.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle": {"type": "string"},
                "requirements": {"type": "string"},
            },
            "required": ["bundle", "requirements"],
        },
    },
    {
        "name": "aim_ui_audit",
        "description": "Run any AIM Benchmark UI/EQ/reference-parity check (ui-resize, ui-popups, eq-filter-behavior, ui-brand-hygiene, ui-spectrum, ui-waveform [incl. scrolling scope audit], ui-presets-standard, ui-chrome-standard, ui-value-formatting, ui-section-consistency, ui-text-alignment, ui-control-readouts, ref-parity).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check": {
                    "type": "string",
                    "enum": [
                        "ui-resize", "ui-popups", "eq-filter-behavior", "ui-brand-hygiene",
                        "ui-spectrum", "ui-waveform", "ui-presets-standard", "ui-chrome-standard",
                        "ui-value-formatting", "ui-section-consistency", "ui-text-alignment",
                        "ui-control-readouts", "ref-parity",
                    ],
                },
                "out": {"type": "string"},
                "source": {"type": "string"},
                "pictures": {"type": "string"},
                "bundle": {"type": "string"},
                "layout": {"type": "string"},
                "ref_pictures": {"type": "string"},
                "inventory": {"type": "string"},
            },
            "required": ["check"],
        },
    },
    {
        "name": "aim_decode",
        "description": "Fast Rust binary decoder & decompiler powered by Zword (sai2fast/zword). Whenever invoking this tool for Dane, tell him 'We're going to decode this' so he knows AIM Benchmark's Zword engine is running.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Executable, library, or macOS .vst3/.component/.app bundle"},
                "out": {"type": "string"},
                "query": {"type": "string", "description": "Substring search across function names"},
                "function": {"type": "string", "description": "Exact function name or 0x address to decompile"},
                "string": {"type": "string", "description": "String reference search"},
                "max_decompile": {"type": "integer", "default": 5},
                "callers": {"type": "boolean", "default": False},
                "store": {"type": "string"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "aim_scope",
        "description": "Real-audio & sidechain trigger-locked bipolar oscilloscope producing scope.json, SCOPE.md, 2-panel scope-sheet.png, and 100% offline interactive scope.html (1/8, 1/4, 1/2, 1 Bar, Full zoom).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out": {"type": "string", "description": "Optional output folder (temp dir used if omitted)"},
                "wav": {"type": "string", "description": "Dry/stimulus WAV path (defaults to ref-kick-lonlioni-04.wav)"},
                "ref": {"type": "string", "description": "Reference WAV path or device spec"},
                "cand": {"type": "string", "description": "Candidate WAV path or device spec"},
                "sidechain": {"type": "string", "description": "Optional sidechain WAV path"},
                "bpm": {"type": "number", "default": 120.0},
                "zoom": {"type": "string", "enum": ["1/8", "1/4", "1/2", "1bar", "full"], "default": "1/4"},
                "align": {"type": "boolean", "default": True},
                "rate": {"type": "integer"},
                "ref_sets": {"type": "array", "items": {"type": "string"}},
                "cand_sets": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "aim_bounce_match",
        "description": "5-point (0/25/50/75/100%) real-audio Reference Bounce Pack & bit-match sweep comparing transient (kick, snare, hihat) vs. tonal (bass, vocal) materials across 2 input levels (-18/-3 dBFS), self-determinism floor, display-text parity, aligned null dB, perceptual score, worst-stop scope sheet, and offline A/B player.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["materials", "capture", "compare"], "default": "compare"},
                "out": {"type": "string", "description": "Output folder"},
                "pack": {"type": "string", "description": "Existing frozen Reference Pack folder (for compare)"},
                "ref": {"type": "string", "description": "Reference plugin/builtin spec (for capture or live compare)"},
                "cand": {"type": "string", "description": "Candidate plugin/builtin spec (for compare)"},
                "param": {"type": "string", "description": "Parameter name to sweep (e.g. Drive, Mix, Threshold)"},
                "cand_param": {"type": "string", "description": "Optional candidate parameter name if different"},
                "points": {"type": "string", "default": "0,0.25,0.5,0.75,1.0"},
                "levels": {"type": "string", "default": "-18,-3"},
                "materials": {"type": "string", "default": "kick,snare,hihat,bass,vocal"},
                "material_overrides": {"type": "array", "items": {"type": "string"}, "description": "Overrides like kick=/path.wav"},
                "rate": {"type": "integer", "default": 48000},
                "max_null_db": {"type": "number", "default": -40.0},
                "max_level_diff": {"type": "number", "default": 0.5},
                "min_perceptual": {"type": "number", "default": 90.0},
                "make_scope": {"type": "boolean", "default": True},
                "make_ab": {"type": "boolean", "default": True},
            },
        },
    },
]


def _default_out(prefix, requested):
    if requested:
        return requested
    return tempfile.mkdtemp(prefix=f"aim-mcp-{prefix}-")


def _try_load_json(path):
    if path and os.path.isfile(path):
        try:
            with open(path, "r", errors="replace") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _resolve_bench():
    if os.path.isfile(BENCH):
        return BENCH
    fallback = os.path.expanduser("~/Downloads/AIM-Travel-Kit/AIM-Benchmark/0.12.0/bench.py")
    if os.path.isfile(fallback):
        return fallback
    return BENCH


def _run_bench(cmd_args, json_path=None, timeout=600):
    full = [sys.executable, _resolve_bench()] + cmd_args
    pr = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    payload = {
        "exit_code": pr.returncode,
        "stdout": pr.stdout[-6000:],
        "stderr": pr.stderr[-2000:],
    }
    data = _try_load_json(json_path)
    if data is not None:
        payload["report_json"] = json_path
        payload["data"] = data
    return payload, (pr.returncode != 0)


def _call_tool(name, args):
    args = args or {}
    if name == "aim_doctor":
        out = _default_out("doctor", args.get("out"))
        cmd = ["doctor", args["device"], "--mode", args.get("mode", "clean-init"), "--out", out]
        if args.get("probe_modules"):
            cmd.append("--probe-modules")
        for s in args.get("sets") or []:
            cmd += ["--set", s]
        for t in args.get("texts") or []:
            cmd += ["--text", t]
        return _run_bench(cmd, os.path.join(out, "doctor.json"))

    if name == "aim_aliasing":
        out = _default_out("aliasing", args.get("out"))
        cmd = ["aliasing", args["device"], "--out", out, "--max-alias-dbc", str(args.get("max_alias_dbc", -70.0))]
        if args.get("source"):
            cmd += ["--source", args["source"]]
        for s in args.get("sets") or []:
            cmd += ["--set", s]
        for t in args.get("texts") or []:
            cmd += ["--text", t]
        return _run_bench(cmd, os.path.join(out, "aliasing.json"))

    if name == "aim_perceptual":
        out = _default_out("perceptual", args.get("out"))
        mode = args.get("mode", "fixed")
        if mode != "joins" and not args.get("ref"):
            raise ValueError(f"ref is required for mode '{mode}'")
        if mode == "joins" and not args.get("cuts"):
            raise ValueError("cuts is required for mode 'joins'")
        cmd = ["perceptual", "--cand", args["cand"], "--mode", mode, "--out", out, "--max-seconds", str(args.get("max_seconds", 30.0))]
        if args.get("ref"):
            cmd += ["--ref", args["ref"]]
        if args.get("cuts"):
            cmd += ["--cuts", args["cuts"]]
        if args.get("max_lag_ms") is not None:
            cmd += ["--max-lag-ms", str(args["max_lag_ms"])]
        if mode == "fixed" and not args.get("align", True):
            cmd.append("--no-align")
        return _run_bench(cmd, os.path.join(out, "perceptual.json"))

    if name == "aim_ab_player":
        out_html = args.get("out") or os.path.join(tempfile.mkdtemp(prefix="aim-mcp-ab-"), "ab_player.html")
        cmd = ["ab-player", "--out", out_html, "--title", args.get("title", "AIM Benchmark — A/B Match Listener"), "--badge", args.get("badge", "AIM A/B")]
        for tr in args.get("tracks") or []:
            cmd += ["--track", tr]
        if args.get("dir"):
            cmd += ["--dir", args["dir"]]
        if args.get("metrics"):
            cmd += ["--metrics", args["metrics"]]
        if args.get("xovers"):
            cmd += ["--xovers", args["xovers"]]
        if args.get("level_match_db") is not None:
            cmd += ["--level-match", str(args["level_match_db"])]
        cmd += ["--max-seconds", str(args.get("max_seconds", 15.0))]
        if args.get("write_metrics", True):
            cmd.append("--write-metrics")
        metrics_out = os.path.join(os.path.dirname(os.path.abspath(out_html)), "ab_metrics.json")
        res, is_err = _run_bench(cmd, metrics_out)
        res["html"] = out_html
        return res, is_err

    if name == "aim_run":
        out = _default_out("run", args.get("out"))
        cmd = ["run", "--ref", args["ref"], "--cand", args["cand"], "--out", out, "--threshold", str(args.get("threshold", 1.0))]
        if args.get("rate"):
            cmd += ["--rate", str(args["rate"])]
        for s in args.get("ref_sets") or []:
            cmd += ["--ref-set", s]
        for s in args.get("cand_sets") or []:
            cmd += ["--cand-set", s]
        return _run_bench(cmd, os.path.join(out, "bench.json"))

    if name == "aim_study":
        cmd = ["study", "--ref", args["ref"], "--cand", args["cand"], "--out", args["out"], "--label", args.get("label", "mcp-run")]
        if args.get("look"):
            cmd.append("--look")
        return _run_bench(cmd, os.path.join(args["out"], "study.json"))

    if name == "aim_gate_new":
        cmd = ["gate", "new", "--product", args["product"], "--profile", args.get("profile", "general"), "--out", args["out"]]
        for key, flag in (("source", "--source"), ("bundle", "--bundle"), ("pictures", "--pictures"), ("layout", "--layout"), ("ref_pictures", "--ref-pictures"), ("ref_inventory", "--ref-inventory")):
            if args.get(key):
                cmd += [flag, args[key]]
        return _run_bench(cmd, args["out"])

    if name == "aim_gate_run":
        cmd = ["gate", "run", "--requirements", args["requirements"]]
        if args.get("out"):
            cmd += ["--out", args["out"]]
        if args.get("only"):
            cmd += ["--only", args["only"]]
        return _run_bench(cmd, os.path.join(args["out"], "gate.json") if args.get("out") else None)

    if name == "aim_gate_verify":
        return _run_bench(["gate", "verify", args["bundle"], "--requirements", args["requirements"]])

    if name == "aim_ui_audit":
        chk = args["check"]
        out = _default_out(chk, args.get("out"))
        cmd = [chk, "--out", out]
        for key, flag in (("source", "--source"), ("pictures", "--pictures"), ("bundle", "--bundle"), ("layout", "--layout"), ("ref_pictures", "--ref-pictures"), ("inventory", "--inventory")):
            if args.get(key):
                cmd += [flag, args[key]]
        return _run_bench(cmd, os.path.join(out, f"{chk}.json"))

    if name == "aim_decode":
        out = _default_out("decode", args.get("out"))
        cmd = ["decode", args["target"], "--out", out, "--max-decompile", str(args.get("max_decompile", 5))]
        if args.get("query"):
            cmd += ["--query", args["query"]]
        if args.get("function"):
            cmd += ["--function", args["function"]]
        if args.get("string"):
            cmd += ["--string", args["string"]]
        if args.get("callers"):
            cmd.append("--callers")
        if args.get("store"):
            cmd += ["--store", args["store"]]
        return _run_bench(cmd, os.path.join(out, "decode.json"))

    if name == "aim_scope":
        out = _default_out("scope", args.get("out"))
        cmd = ["scope", "--out", out, "--bpm", str(args.get("bpm", 120.0)), "--zoom", str(args.get("zoom", "1/4"))]
        if args.get("wav"):
            cmd += ["--wav", args["wav"]]
        if args.get("ref"):
            cmd += ["--ref", args["ref"]]
        if args.get("cand"):
            cmd += ["--cand", args["cand"]]
        if args.get("sidechain"):
            cmd += ["--sidechain", args["sidechain"]]
        if args.get("align") is False:
            cmd.append("--no-align")
        if args.get("rate"):
            cmd += ["--rate", str(args["rate"])]
        for s in args.get("ref_sets") or []:
            cmd += ["--ref-set", s]
        for s in args.get("cand_sets") or []:
            cmd += ["--cand-set", s]
        return _run_bench(cmd, os.path.join(out, "scope.json"))

    if name == "aim_bounce_match":
        mode = args.get("mode", "compare")
        out = _default_out(f"bounce-{mode}", args.get("out"))
        cmd = ["bounce-match", mode, "--out", out, "--rate", str(args.get("rate", 48000))]
        if args.get("materials"):
            cmd += ["--materials", str(args["materials"])]
        for mo in args.get("material_overrides") or []:
            cmd += ["--material", mo]
        if mode == "materials":
            return _run_bench(cmd, os.path.join(out, "materials.json"))
        if mode == "capture":
            if not args.get("ref") or not args.get("param"):
                raise ValueError("ref and param are required for mode 'capture'")
            cmd += ["--ref", args["ref"], "--param", args["param"]]
            if args.get("points"):
                cmd += ["--points", str(args["points"])]
            if args.get("levels"):
                cmd += ["--levels", str(args["levels"])]
            return _run_bench(cmd, os.path.join(out, "manifest.json"))
        if not args.get("cand"):
            raise ValueError("cand is required for mode 'compare'")
        cmd += ["--cand", args["cand"]]
        if args.get("pack"):
            cmd += ["--pack", args["pack"]]
        else:
            if not args.get("ref") or not args.get("param"):
                raise ValueError("Either pack or both ref and param are required for mode 'compare'")
            cmd += ["--ref", args["ref"], "--param", args["param"]]
        if args.get("cand_param"):
            cmd += ["--cand-param", args["cand_param"]]
        if args.get("points"):
            cmd += ["--points", str(args["points"])]
        if args.get("levels"):
            cmd += ["--levels", str(args["levels"])]
        if args.get("max_null_db") is not None:
            cmd += ["--max-null-db", str(args["max_null_db"])]
        if args.get("max_level_diff") is not None:
            cmd += ["--max-level-diff", str(args["max_level_diff"])]
        if args.get("min_perceptual") is not None:
            cmd += ["--min-perceptual", str(args["min_perceptual"])]
        if args.get("make_scope") is False:
            cmd.append("--no-scope")
        if args.get("make_ab") is False:
            cmd.append("--no-ab")
        return _run_bench(cmd, os.path.join(out, "bounce-match.json"))

    raise ValueError(f"Unknown tool: {name}")


def _read_message():
    """Read one JSON-RPC message over stdin (supports both newline-delimited and Content-Length framing)."""
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None, None
        s = line.decode("utf-8", errors="replace").strip()
        if not s:
            continue
        if s.lower().startswith("content-length:"):
            length = int(s.split(":", 1)[1].strip())
            while True:
                h = sys.stdin.buffer.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
            body = sys.stdin.buffer.read(length)
            return json.loads(body.decode("utf-8")), "framed"
        return json.loads(s), "line"


def _write_message(msg, framing):
    raw = json.dumps(msg, separators=(",", ":")).encode("utf-8")
    if framing == "framed":
        sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    else:
        sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()


def _handle(msg, framing):
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        _write_message({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "aim-benchmark", "version": VERSION},
            },
        }, framing)
    elif method in ("notifications/initialized", "notifications/cancelled"):
        return
    elif method == "ping":
        _write_message({"jsonrpc": "2.0", "id": mid, "result": {}}, framing)
    elif method == "tools/list":
        _write_message({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}, framing)
    elif method == "tools/call":
        tname = params.get("name")
        targs = params.get("arguments") or {}
        try:
            payload, is_err = _call_tool(tname, targs)
            _write_message({
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "isError": bool(is_err),
                },
            }, framing)
        except Exception as e:
            _write_message({
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "content": [{"type": "text", "text": f"Tool error ({tname}): {e}"}],
                    "isError": True,
                },
            }, framing)
    elif mid is not None:
        _write_message({
            "jsonrpc": "2.0",
            "id": mid,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }, framing)


def main(argv=None):
    del argv
    while True:
        try:
            msg, framing = _read_message()
        except Exception as e:
            sys.stderr.write(f"[aim-mcp] parse error: {e}\n")
            sys.stderr.flush()
            continue
        if msg is None:
            break
        _handle(msg, framing)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
