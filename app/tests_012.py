#!/usr/bin/env python3
"""Feature & regression test suite for AIM Benchmark 0.12.0."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
BENCH = os.path.join(HERE, "bench.py")


def test_doctor_builtins(td):
    # 1. identity passes clean-init
    o1 = os.path.join(td, "doc_id")
    r1 = subprocess.run([PY, BENCH, "doctor", "builtin:identity", "--mode", "clean-init", "--out", o1], capture_output=True, text=True)
    assert r1.returncode == 0, f"Expected identity PASS: {r1.stdout}\n{r1.stderr}"
    assert os.path.isfile(os.path.join(o1, "doctor-sheet.png"))
    assert os.path.isfile(os.path.join(o1, "DOCTOR.md"))

    # 2. +3 dB boost fails clean-init
    o2 = os.path.join(td, "doc_gain")
    r2 = subprocess.run([PY, BENCH, "doctor", "builtin:gain:3.0", "--mode", "clean-init", "--out", o2], capture_output=True, text=True)
    assert r2.returncode == 1, f"Expected +3 dB FAIL: {r2.stdout}"

    # 3. 40 Hz HP fails clean-init
    o3 = os.path.join(td, "doc_hp")
    r3 = subprocess.run([PY, BENCH, "doctor", "builtin:hp:40", "--mode", "clean-init", "--out", o3], capture_output=True, text=True)
    assert r3.returncode == 1, f"Expected 40 Hz HP FAIL: {r3.stdout}"

    # 4. tanh:2 fails clean-init (harmonics) and passes character-allowed
    o4 = os.path.join(td, "doc_tanh_clean")
    r4 = subprocess.run([PY, BENCH, "doctor", "builtin:tanh:2.0", "--mode", "clean-init", "--out", o4], capture_output=True, text=True)
    assert r4.returncode == 1, f"Expected tanh FAIL on clean-init: {r4.stdout}"

    o5 = os.path.join(td, "doc_tanh_char")
    r5 = subprocess.run([PY, BENCH, "doctor", "builtin:tanh:2.0", "--mode", "character-allowed", "--out", o5], capture_output=True, text=True)
    assert r5.returncode == 0, f"Expected tanh PASS on character-allowed: {r5.stdout}"

    # 5. high self-noise fails clean-init
    o6 = os.path.join(td, "doc_noise")
    r6 = subprocess.run([PY, BENCH, "doctor", "builtin:noise:-75", "--mode", "clean-init", "--out", o6], capture_output=True, text=True)
    assert r6.returncode == 1, f"Expected noise FAIL: {r6.stdout}"
    print("PASS: aim-bench doctor (identity, +3 dB, 40 Hz HP, tanh clean/char, self-noise)")


def test_limiter_stress_and_gate_new(td):
    ols = os.path.join(td, "lim_stress")
    r = subprocess.run(
        [PY, BENCH, "limiter-stress", "--cand", "Identity|builtin:identity", "--cand", "Tanh2|builtin:tanh:2.0", "--pushes", "0,6,12", "--out", ols],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"limiter-stress failed: {r.stdout}\n{r.stderr}"
    assert os.path.isfile(os.path.join(ols, "limiter-stress.png"))
    j = json.load(open(os.path.join(ols, "limiter-stress.json")))
    assert j["candidates"][1]["steps"][-1]["sine_thd_pct"] > j["candidates"][0]["steps"][-1]["sine_thd_pct"]

    req = os.path.join(td, "REQ.json")
    rg = subprocess.run([PY, BENCH, "gate", "new", "--product", "TestPlug", "--profile", "general", "--out", req], capture_output=True, text=True)
    assert rg.returncode == 0, rg.stderr
    rj = json.load(open(req))
    assert any(c.get("kind") == "audio-baseline" for c in rj["requirements"])
    print("PASS: limiter-stress + gate new (audio-baseline wired)")


def main():
    with tempfile.TemporaryDirectory() as td:
        test_doctor_builtins(td)
        test_limiter_stress_and_gate_new(td)
    print("ALL PASS")


if __name__ == "__main__":
    main()
