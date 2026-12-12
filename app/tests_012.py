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
    preset_reqs = [c for c in rj["requirements"] if c.get("kind") == "ui-presets-standard"]
    assert preset_reqs and preset_reqs[0].get("require_folder_picker") is True
    print("PASS: limiter-stress + gate new (audio-baseline + require_folder_picker wired)")


def _write_file(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(s)


def _run_preset_audit(td, tag, files_dict, extra_args=()):
    src = os.path.join(td, f"src_{tag}")
    out = os.path.join(td, f"out_{tag}")
    for rel, content in files_dict.items():
        _write_file(os.path.join(src, rel), content)
    cmd = [PY, BENCH, "ui-presets-standard", "--source", src, "--out", out, *extra_args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    j = json.load(open(os.path.join(out, "ui-presets-standard.json")))
    return r, j


def test_preset_save_ux_standard(td):
    base_proc = """
    class TestProc : public juce::AudioProcessor {
    public:
        juce::File currentPresetFile;
        juce::String sleekPresetName { "Init" };
        bool savePreset(const juce::File&) { return true; }
    };
    """
    base_hdr = """
    struct NameBox {
        bool isNameTaken() const { return false; }
        void openWithFolder() {
            const char* a = "<none>"; const char* b = "+ New Folder...";
            const char* w = "A preset with this name is there: Replace writes over it.";
            const char* k = "Replace";
        }
    };
    struct SleekHeader {
        NameBox box;
        void flashSaved() { savedFlashUntil = 1400; const char* badge = "SAVED"; }
        void openPresets() {
            const char* t[] = { "Factory presets", "User presets" };
            const char* r[] = { "Init", "Save Preset", "Save Preset As...", "Save as Default", "Copy Preset", "Paste Preset", "Open user presets folder" };
            juce::SystemClipboard::copyTextToClipboard("x");
        }
        void save(bool asNew) {
            box.openWithFolder();
            if (proc.savePreset(f)) flashSaved();
        }
    };
    """

    # 1. Compliant plugin passes strictly with --require-folder-picker
    r_ok, j_ok = _run_preset_audit(td, "ok", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": base_hdr}, ("--require-folder-picker",))
    assert r_ok.returncode == 0 and j_ok["errors"] == 0 and j_ok["warnings"] == 0, j_ok

    # 2. Native FileBrowserComponent::saveMode in header bar -> FAIL presets-native-save-dialog
    bad_native = base_hdr + "\nvoid legacySave() { chooser->launchAsync(juce::FileBrowserComponent::saveMode, cb); }\n"
    r_nat, j_nat = _run_preset_audit(td, "native", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": bad_native}, ("--require-folder-picker",))
    assert r_nat.returncode == 1 and any(i["kind"] == "presets-native-save-dialog" for i in j_nat["issues"]), j_nat

    # 3. Silent overwrite without opening dialog -> FAIL presets-silent-overwrite
    bad_silent = base_hdr.replace("box.openWithFolder();", "if (!asNew && currentPresetFile.existsAsFile()) { proc.savePreset(currentPresetFile); return; } box.openWithFolder();")
    r_sil, j_sil = _run_preset_audit(td, "silent", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": bad_silent}, ("--require-folder-picker",))
    assert r_sil.returncode == 1 and any(i["kind"] == "presets-silent-overwrite" for i in j_sil["issues"]), j_sil

    # 4. Missing Replace guard -> FAIL presets-missing-replace-guard
    bad_rep = base_hdr.replace("Replace", "SaveOnly").replace("writes over it", "saves it")
    r_rep, j_rep = _run_preset_audit(td, "replace", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": bad_rep}, ("--require-folder-picker",))
    assert r_rep.returncode == 1 and any(i["kind"] == "presets-missing-replace-guard" for i in j_rep["issues"]), j_rep

    # 5. Missing SAVED flash -> FAIL presets-missing-saved-flash
    bad_flash = base_hdr.replace("flashSaved", "noop").replace("savedFlashUntil", "x").replace('"SAVED"', '"OK"')
    r_fl, j_fl = _run_preset_audit(td, "noflash", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": bad_flash}, ("--require-folder-picker",))
    assert r_fl.returncode == 1 and any(i["kind"] == "presets-missing-saved-flash" for i in j_fl["issues"]), j_fl

    # 6. Unchecked save write before flashSaved() -> FAIL presets-unchecked-save-write
    bad_chk = base_hdr.replace("if (proc.savePreset(f)) flashSaved();", "proc.savePreset(f);\n            flashSaved();")
    r_chk, j_chk = _run_preset_audit(td, "unchecked", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": bad_chk}, ("--require-folder-picker",))
    assert r_chk.returncode == 1 and any(i["kind"] == "presets-unchecked-save-write" for i in j_chk["issues"]), j_chk

    # 7. Active preset state missing from Processor (only on Editor) -> FAIL presets-state-not-on-processor
    bad_proc = """
    class TestProc : public juce::AudioProcessor {
    public:
        bool savePreset(const juce::File&) { return true; }
    };
    """
    r_pr, j_pr = _run_preset_audit(td, "noprocstate", {"PluginProcessor.h": bad_proc, "SleekHeader.cpp": "struct E { juce::File currentPresetFile; };\n" + base_hdr}, ("--require-folder-picker",))
    assert r_pr.returncode == 1 and any(i["kind"] == "presets-state-not-on-processor" for i in j_pr["issues"]), j_pr

    # 8. Tab switch clears active name without clearing currentPresetFile -> FAIL presets-stale-file-on-reset
    bad_tab = """
    void onTabClick(TestProc& p) {
        p.sleekPresetName.clear();
        p.repaint();
    }
    """
    r_tab, j_tab = _run_preset_audit(td, "stalefile", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": base_hdr, "SleekSoundRow.cpp": bad_tab}, ("--require-folder-picker",))
    assert r_tab.returncode == 1 and any(i["kind"] == "presets-stale-file-on-reset" for i in j_tab["issues"]), j_tab

    # 9. Missing folder picker: FAIL with --require-folder-picker, PASS with 1 warning without it (flat-folder legacy mode)
    flat_hdr = base_hdr.replace("openWithFolder", "openSimple").replace("<none>", "flat").replace("+ New Folder...", "flat2")
    r_ff, j_ff = _run_preset_audit(td, "flat_req", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": flat_hdr}, ("--require-folder-picker",))
    assert r_ff.returncode == 1 and any(i["kind"] == "presets-missing-folder-picker" and i["severity"] == "error" for i in j_ff["issues"]), j_ff
    r_fw, j_fw = _run_preset_audit(td, "flat_warn", {"PluginProcessor.h": base_proc, "SleekHeader.cpp": flat_hdr})
    assert r_fw.returncode == 0 and j_fw["warnings"] >= 1 and any(i["kind"] == "presets-missing-folder-picker" and i["severity"] == "warning" for i in j_fw["issues"]), j_fw

    print("PASS: Preset Save UX Standard (all 9 pass/fail/warn checks verified)")


def main():
    with tempfile.TemporaryDirectory() as td:
        test_doctor_builtins(td)
        test_limiter_stress_and_gate_new(td)
        test_preset_save_ux_standard(td)
    print("ALL PASS")


if __name__ == "__main__":
    main()
