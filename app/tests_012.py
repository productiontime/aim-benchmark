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


def test_ui_value_formatting(td):
    sys.path.insert(0, os.path.join(HERE, "look"))
    import ui_standards as US

    # Precision parser unit tests
    for bad_txt in ("0.975066%", "6.94462%", "-3.4829 dB", "12.8473 ms", "109.842 Hz", "120.45 BPM", "0.250 s"):
        assert US.check_display_value_precision(bad_txt), f"Expected precision violation for {bad_txt}"
    for ok_txt in ("9%", "0%", "13%", "100%", "-3.5 dB", "+2 dB", "0.25 ms", "1.50 ms", "0.25 s", "Q: 0.71", "v1.8.4.1"):
        assert not US.check_display_value_precision(ok_txt), f"Unexpected precision violation for {ok_txt}: {US.check_display_value_precision(ok_txt)}"

    # 2026-12-17 Dane-approved number rules (research/number-standards 2026-12-17/BEFORE-AFTER.md): every "before" fails,
    # every "after" passes.
    before = [("Limiter Plateau Attack", "16.1364 ms"), ("Easy Compression Release", "1347 ms"), ("BriVerb Decay", "14.36 s"),
              ("Compressor attack ms", "400.01"), ("Compressor ratio", "20.80"), ("OTT-MASTER Depth", "2.00 %"), ("British Amount", "60.00"),
              ("Band 1 Freq", "6049.2Hz"), ("Band 1 Freq", "49.59Hz"), ("Band 1 Gain", "+6.00dB"), ("Band 1 Q", "9.146"),
              ("Band 1 Slope/Shape", "0.4000000"), ("Saturation EQ 1 Frequency", "1674.50"), ("Room Gate Release", "1147 ms"),
              ("Attack", "11.80"), ("Threshold", "-0.00"), ("Stressor ONE Input", "-24.0000000"), ("Resonance A HiPass", "391.281 Hz"),
              ("Resonance A HiPass", "20.00 kHz"), ("Easy Compression Ratio", "16.9184:1"), ("AFTERGLOW Mix", "6.94462%"), ("Mix", "50.0 %"),
              ("Band 1 Gain", "6.0 dB")]  # Dane 2026-12-17: "Show +"
    after = [("Limiter Plateau Attack", "16 ms"), ("Limiter Plateau Attack", "0.10 ms"), ("Easy Compression Release", "1.35 s"),
             ("BriVerb Decay", "14.4 s"), ("Compressor attack ms", "400 ms"), ("Compressor ratio", "21:1"), ("OTT-MASTER Depth", "2 %"),
             ("British Amount", "60 %"), ("Band 1 Freq", "6.0 kHz"), ("Band 1 Freq", "49.6 Hz"), ("Band 1 Gain", "+6.0 dB"),
             ("Output", "0.0 dB"), ("Knee", "6.0 dB"), ("Band 1 Q", "0.48"), ("Band 1 Q", "9.15"), ("Saturation EQ 1 Frequency", "1.7 kHz"),
             ("Threshold", "0.0 dB"), ("Stressor ONE Input", "-24.0 dB"), ("Resonance A HiPass", "391 Hz"), ("Resonance A HiPass", "20 kHz"),
             ("Easy Compression Ratio", "17:1"), ("Easy Compression Ratio", "3.5:1"), ("AFTERGLOW Mix", "7 %"), ("Delay Time", "1333 ms"),
             ("Ratio", "ALL"), ("Band 1 Shape", "Bell"), ("Mix", "6.5 %")]
    for nm, t in before:
        assert US.check_param_readout(nm, t), f"Expected a rule failure for {nm} = {t}"
    for nm, t in after:
        assert not US.check_param_readout(nm, t), f"Unexpected failure for {nm} = {t}: {US.check_param_readout(nm, t)}"

    # Extended 2026-12-17 rules: Out positive '+', typographic minus in OCR, extended note values
    assert US.check_param_readout("Out", "3.0 dB"), "Expected positive Out without + to fail"
    assert not US.check_param_readout("Out", "+3.0 dB"), "Expected +3.0 dB on Out to pass"
    assert US.check_display_value_precision("\u22120.0 dB"), "Expected typographic minus zero in OCR to fail"
    for nv in ("1/8D", "1/8T", "2/1", "4/1"):
        assert not US.check_param_readout("Delay Rate", nv), f"Expected extended note {nv} to pass"

    # Hybrid standard (2026-12-17): musical note-division scales auto-protected, no 3.3k freq shorthand, units on vintage gains, LUFS ready
    glue_scale = ["1/64", "1/32", "1/16", "1/8", "1/4", "1/2", "3/4", "1"]
    for gv in glue_scale:
        assert not US.check_param_readout("Dane Glue Attack", gv, scale=glue_scale), f"Musical scale value {gv} should pass"
    assert US.check_param_readout("Hardware 69 Mid Freq", "3.3k"), "Expected bare 3.3k frequency shorthand to fail"
    assert not US.check_param_readout("Hardware 69 Mid Freq", "3.3 kHz"), "Expected 3.3 kHz to pass"
    assert US.check_param_readout("Daily LA2A Gain", "50.0"), "Expected bare 50.0 on LA2A Gain to fail under default units rule"
    assert not US.check_param_readout("Daily LA2A Gain", "+12.0 dB"), "Expected +12.0 dB on LA2A Gain to pass"
    assert not US.check_param_readout("Target Loudness", "-14.0 LUFS"), "Expected -14.0 LUFS to pass"
    assert not US.check_param_readout("Target Loudness", "+1.5 LUFS"), "Expected +1.5 LUFS to pass"
    assert US.check_display_value_precision("-14.05 LUFS"), "Expected 2-decimal LUFS to fail"
    assert US.check_display_value_precision("-0.0 LUFS"), "Expected -0.0 LUFS to fail"

    # Bundled blocks/DaneNumbers.h drop-in formatter exists with TidyFloat + fmtLufs
    dn_path = os.path.join(HERE, "blocks", "DaneNumbers.h")
    dn_txt = open(dn_path).read()
    assert os.path.isfile(dn_path) and "class TidyFloat" in dn_txt and "fmtLufs" in dn_txt, "Expected bundled blocks/DaneNumbers.h with fmtLufs"

    # Bad C++ formatting -> FAIL
    bad_src = os.path.join(td, "vf_bad")
    _write_file(
        os.path.join(bad_src, "BlendKnob.cpp"),
        """
        juce::String fmtPct(float mix) { return juce::String(mix) + "%"; }
        juce::String fmtDb(float db) { return juce::String(db, 4) + " dB"; }
        std::string fmtMs(double ms) { return std::to_string(ms) + " ms"; }
        """,
    )
    rb = subprocess.run([PY, BENCH, "ui-value-formatting", "--source", bad_src, "--out", os.path.join(td, "vf_bad_out")], capture_output=True, text=True)
    jb = json.load(open(os.path.join(td, "vf_bad_out", "ui-value-formatting.json")))
    kinds = {i["kind"] for i in jb["issues"]}
    assert rb.returncode == 1 and "value-unrounded-juce-string" in kinds and "value-excessive-decimals" in kinds and "value-raw-to-string" in kinds, jb

    # Good C++ formatting -> PASS
    good_src = os.path.join(td, "vf_good")
    _write_file(
        os.path.join(good_src, "BlendKnob.cpp"),
        """
        juce::String fmtPct(float mix) { return juce::String(juce::roundToInt(mix)) + "%"; }
        juce::String fmtDb(float db) { return juce::String(db, 1) + " dB"; }
        juce::String fmtQ(float q) { return "Q: " + juce::String(q, 2); }
        """,
    )
    rg = subprocess.run([PY, BENCH, "ui-value-formatting", "--source", good_src, "--out", os.path.join(td, "vf_good_out")], capture_output=True, text=True)
    assert rg.returncode == 0, rg.stdout

    # Gate params-hygiene mock test catching "6.94462%" in live scale
    sys.path.insert(0, os.path.join(HERE, "gate"))
    import gate as GT
    mock_bundle = os.path.join(td, "MockPlug.vst3")
    os.makedirs(mock_bundle, exist_ok=True)
    req_p = os.path.join(td, "REQ_hyg.json")
    json.dump({"product": "MockPlug", "version": "1.0", "build": {"bundles": [mock_bundle]}, "requirements": []}, open(req_p, "w"))
    bad_json_p = os.path.join(td, "bad_params.json")
    open(bad_json_p, "w").write(json.dumps({"parameters": [{"index": 0, "name": "Blend", "steps": 0, "scale": ["0%", "6.94462%", "100%"]}]}))
    hyg_out = os.path.join(td, "hyg_out")
    os.makedirs(hyg_out, exist_ok=True)
    ok_hyg, sum_hyg, findings_hyg, _ = GT.k_params_hygiene(
        GT.load(req_p),
        {"id": "params-hygiene", "kind": "params-hygiene", "list_cmd": f'cat "{bad_json_p}"'},
        hyg_out,
    )
    assert not ok_hyg and any("6.94462%" in f for f in findings_hyg), (sum_hyg, findings_hyg)

    # Gate params-hygiene check_readout=True vs False + accepted_hardware_dials
    ro_json_p = os.path.join(td, "readout_params.json")
    open(ro_json_p, "w").write(json.dumps({
        "parameters": [
            {"index": 0, "name": "LA2A GAIN", "steps": 0, "scale": ["0", "50", "100"]},
            {"index": 1, "name": "Attack", "steps": 0, "scale": ["10.00", "25.00"]},
            {"index": 2, "name": "Output", "steps": 0, "scale": ["0.0 dB", "3.0 dB"]},
        ]
    }))
    hyg_adv = os.path.join(td, "hyg_adv")
    os.makedirs(hyg_adv, exist_ok=True)
    ok_adv, sum_adv, _, _ = GT.k_params_hygiene(
        GT.load(req_p),
        {"id": "params-hygiene", "kind": "params-hygiene", "check_readout": False, "list_cmd": f'cat "{ro_json_p}"'},
        hyg_adv,
    )
    assert ok_adv and "readout notes" in sum_adv, (ok_adv, sum_adv)

    hyg_enf = os.path.join(td, "hyg_enf")
    os.makedirs(hyg_enf, exist_ok=True)
    ok_enf, sum_enf, find_enf, _ = GT.k_params_hygiene(
        GT.load(req_p),
        {
            "id": "params-hygiene",
            "kind": "params-hygiene",
            "check_readout": True,
            "accepted_hardware_dials": ["LA2A GAIN"],
            "list_cmd": f'cat "{ro_json_p}"',
        },
        hyg_enf,
    )
    assert not ok_enf and any("Attack" in f for f in find_enf) and not any("LA2A GAIN" in f for f in find_enf), (sum_enf, find_enf)

    # Compliant readout + signed-off hardware dial -> PASS
    ro_ok_p = os.path.join(td, "readout_ok.json")
    open(ro_ok_p, "w").write(json.dumps({
        "parameters": [
            {"index": 0, "name": "LA2A GAIN", "steps": 0, "scale": ["0", "50", "100"]},
            {"index": 1, "name": "Attack", "steps": 0, "scale": ["10 ms", "25 ms"]},
            {"index": 2, "name": "Output", "steps": 0, "scale": ["0.0 dB", "+3.0 dB"]},
        ]
    }))
    hyg_ok = os.path.join(td, "hyg_ok")
    os.makedirs(hyg_ok, exist_ok=True)
    ok_ro, sum_ro, find_ro, _ = GT.k_params_hygiene(
        GT.load(req_p),
        {
            "id": "params-hygiene",
            "kind": "params-hygiene",
            "check_readout": True,
            "accepted_hardware_dials": ["LA2A GAIN"],
            "list_cmd": f'cat "{ro_ok_p}"',
        },
        hyg_ok,
    )
    assert ok_ro, (sum_ro, find_ro)
    print("PASS: ui-value-formatting + upgraded params-hygiene precision checks")


def test_ui_section_consistency(td):
    sys.path.insert(0, os.path.join(HERE, "look"))
    import ui_standards as US

    # 1. Rogue MOVE / REVERB TIME panel (GRID only, 1/4 only, 8 STEPS, Draw below) -> FAIL
    rogue_src = os.path.join(td, "sc_rogue")
    _write_file(
        os.path.join(rogue_src, "03-sections", "reverb", "ReverbMovePanel.h"),
        """
        struct ReverbMovePanel : public juce::Component {
            juce::TextButton r{"RANDOM"}, p{"PATTERN"}, h{"HUMAN"}, pu{"PUSH"};
            juce::TextButton trig{"GRID"}, rate{"1/4"}, steps{"8 STEPS"}, draw{"Draw below"};
        };
        """,
    )
    r1 = subprocess.run([PY, BENCH, "ui-section-consistency", "--source", rogue_src, "--out", os.path.join(td, "sc_r_out")], capture_output=True, text=True)
    j1 = json.load(open(os.path.join(td, "sc_r_out", "ui-section-consistency.json")))
    assert r1.returncode == 1 and any(i["kind"] == "move-standard-drift" for i in j1["issues"]), j1

    # 2. Canonical MOVE panel alongside rogue section panel -> FAIL section-duplicate-standard-ui + ask Dane
    dup_src = os.path.join(td, "sc_dup")
    canonical_code = """
        struct PushMoveBox : public juce::Component {
            juce::TextButton r{"RANDOM"}, p{"PATTERN"}, h{"HUMAN"}, pu{"PUSH"};
            juce::TextButton g{"GRID"}, a{"AUDIO"}, b{"AUDIO + GRID"};
            const char* rates[7] = { "1/4", "1/8", "1/16", "1/32", "1/64", "1 BAR", "1/2" };
            juce::TextButton minus{"-"}, plus{"+"};
            void paint(juce::Graphics&) override {}
        };
    """
    _write_file(os.path.join(dup_src, "06-shared", "PushMove", "PushMoveBox.h"), canonical_code)
    _write_file(
        os.path.join(dup_src, "03-sections", "reverb", "ReverbMovePanel.h"),
        open(os.path.join(rogue_src, "03-sections", "reverb", "ReverbMovePanel.h")).read(),
    )
    r2 = subprocess.run([PY, BENCH, "ui-section-consistency", "--source", dup_src, "--out", os.path.join(td, "sc_d_out")], capture_output=True, text=True)
    j2 = json.load(open(os.path.join(td, "sc_d_out", "ui-section-consistency.json")))
    k2 = {i["kind"] for i in j2["issues"]}
    assert r2.returncode == 1 and "section-duplicate-standard-ui" in k2 and "NEEDS_APPROVAL [ask Dane]" in j2["issues"][0]["msg"], j2

    # 3. Signed-off accepted_deviations suppresses deviation cleanly
    res_acc = US.audit_ui_section_consistency(
        os.path.join(td, "sc_acc_out"),
        source_dir=dup_src,
        accepted_deviations=[{"match": "ReverbMovePanel|duplicate-move-panel", "note": "Dane approved custom reverb move"}],
    )
    assert res_acc["pass"], res_acc

    # 4. Canonical single MOVE panel -> PASS
    ok_src = os.path.join(td, "sc_ok")
    _write_file(os.path.join(ok_src, "06-shared", "PushMove", "PushMoveBox.h"), canonical_code)
    r3 = subprocess.run([PY, BENCH, "ui-section-consistency", "--source", ok_src, "--out", os.path.join(td, "sc_ok_out")], capture_output=True, text=True)
    assert r3.returncode == 0, r3.stdout

    # 5. Canonical MOVE panel with extended note rates (2/1, 4/1, 1/8D, 1/8T) -> PASS
    ext_src = os.path.join(td, "sc_ext")
    ext_code = canonical_code.replace('"1/2"', '"1/2", "1/1", "2/1", "4/1", "1/8D", "1/8T"')
    _write_file(os.path.join(ext_src, "06-shared", "PushMove", "PushMoveBox.h"), ext_code)
    r_ext = subprocess.run([PY, BENCH, "ui-section-consistency", "--source", ext_src, "--out", os.path.join(td, "sc_ext_out")], capture_output=True, text=True)
    assert r_ext.returncode == 0, r_ext.stdout

    # 6. gate new includes both new checks + check_readout on params-hygiene
    req = os.path.join(td, "REQ_new.json")
    subprocess.run([PY, BENCH, "gate", "new", "--product", "TestNew", "--profile", "general", "--out", req], check=True, capture_output=True)
    rj = json.load(open(req))
    kinds = {x["kind"] for x in rj["requirements"]}
    assert "ui-value-formatting" in kinds and "ui-section-consistency" in kinds, kinds
    hyg_req = [x for x in rj["requirements"] if x["kind"] == "params-hygiene"][0]
    assert hyg_req.get("check_readout") is True, hyg_req
    print("PASS: ui-section-consistency + gate new integration")


def test_thdn_no_duplicate_and_paired_compare(td):
    import bench as B
    import types
    args = types.SimpleNamespace(
        sweep_levels=[-30], freqs=[1000], levels=[-18], imd_levels=[-6], mt_levels=[-18],
        step_levels=[-40, -12], settle=0.4, music=None, music_seconds=10, music_peak=-6,
        threshold=1.0, deg_threshold=15.0, gd_threshold_ms=0.5, null_gap=6.0, min_dbc=-130,
    )
    cfg = B.default_cfg(args, 48000)
    assert len(cfg["thdn_levels"]) == len(set(cfg["thdn_levels"])) and cfg["thdn_levels"][-1] == -1, cfg["thdn_levels"]

    # Even if two segments share identical key, occurrence-paired compare compares 1st-to-1st and 2nd-to-2nd -> 0 diffs
    synth = {
        "latency_samples": 484.71,
        "thdn": [
            {"f": 1000, "level": -1, "thdn_db": -103.93, "thd_db": -144.57, "gain_db": -12.7, "floor_dbc": -179.2},
            {"f": 1000, "level": -1, "thdn_db": -107.19, "thd_db": -145.32, "gain_db": -12.7, "floor_dbc": -185.5},
        ],
    }
    sp = B.spread_from_takes(synth, synth)
    diffs, _ = B.compare(synth, synth, cfg, sp)
    assert len(diffs) == 0, f"Expected 0 diffs comparing identical paired takes, got {diffs}"
    assert all(isinstance(k, str) for k in sp), f"Expected JSON-safe str keys in spread: {list(sp)}"
    print("PASS: thdn_levels dedup + occurrence-paired compare")


def test_eq_visual_button_false_positive_fix(td):
    import numpy as np
    from PIL import Image
    sys.path.insert(0, os.path.join(HERE, "look"))
    import ui_standards as US

    # 1. Synthetic closed red button outline (like Daily Compressor POST button) at 1x and 2x -> must PASS
    for scale in (1, 2):
        W, H = 400 * scale, 220 * scale
        img = np.full((H, W, 3), 26, dtype=np.uint8)
        # Simulated popover + dark footer contrast right below the button bottom edge
        img[int(H * 0.65):, :] = [16, 17, 20]
        x0, x1 = 150 * scale, 220 * scale
        y0, y1 = int(H * 0.65) - 22 * scale, int(H * 0.65) - 2
        red = [180, 65, 58]
        t = 2 * scale
        img[y0:y0 + t, x0:x1] = red
        img[y1 - t:y1, x0:x1] = red
        img[y0:y1, x0:x0 + t] = red
        img[y0:y1, x1 - t:x1] = red
        bp = os.path.join(td, f"btn_{scale}x.png")
        Image.fromarray(img).save(bp)
        res = US.audit_eq_filter_behavior(os.path.join(td, f"btn_out_{scale}x"), pictures=[bp])
        assert res["pass"] and res["errors"] == 0, f"Closed button at {scale}x should NOT flag: {res}"

    # 3. Genuine flattened Low Cut and High Cut EQ curves -> both must still FAIL
    flat_lo = np.full((200, 400, 3), 24, dtype=np.uint8)
    flat_lo[0:160, :] = [38, 37, 42]
    flat_lo[160:200, :] = [20, 21, 24]
    for dx in range(80):
        yy = min(158, 78 + dx)
        flat_lo[yy:yy + 2, 220 - dx] = [235, 195, 70]
    flat_lo[157:159, 40:141] = [235, 195, 70]
    plo = os.path.join(td, "flat_low_cut.png")
    Image.fromarray(flat_lo).save(plo)
    r_lo = US.audit_eq_filter_behavior(os.path.join(td, "flat_lo_out"), pictures=[plo])
    assert not r_lo["pass"] and any(i["kind"] == "cut-filter-bottom-clamp-visual" for i in r_lo["issues"]), r_lo

    flat_hi = np.full((200, 400, 3), 24, dtype=np.uint8)
    flat_hi[0:160, :] = [38, 37, 42]
    flat_hi[160:200, :] = [20, 21, 24]
    for dx in range(80):
        yy = min(158, 78 + dx)
        flat_hi[yy:yy + 2, 180 + dx] = [235, 195, 70]
    flat_hi[157:159, 259:360] = [235, 195, 70]
    phi = os.path.join(td, "flat_high_cut.png")
    Image.fromarray(flat_hi).save(phi)
    r_hi = US.audit_eq_filter_behavior(os.path.join(td, "flat_hi_out"), pictures=[phi])
    assert not r_hi["pass"] and any(i["kind"] == "cut-filter-bottom-clamp-visual" for i in r_hi["issues"]), r_hi
    print("PASS: eq-filter-behavior skips closed button outlines (1x/2x) and still catches flat Low/High Cut curves")


def test_ui_text_alignment(td):
    import numpy as np
    from PIL import Image
    sys.path.insert(0, os.path.join(HERE, "look"))
    import ui_standards as US

    # 1. Broken off-center / edge-jammed pill ("REAL BOOTH" style: left_pad=-1, right_pad=89) -> FAIL
    bad_img = np.full((124, 604, 3), 16, dtype=np.uint8)
    bad_img[27:81, 311:555] = [40, 42, 48]  # pill fill
    bad_img[27:29, 311:555] = [78, 82, 92]  # pill top border
    bad_img[79:81, 311:555] = [78, 82, 92]  # pill bottom border
    bad_img[27:81, 311:313] = [78, 82, 92]  # pill left border
    bad_img[27:81, 553:555] = [78, 82, 92]  # pill right border
    p_bad = os.path.join(td, "bad_pill.png")
    Image.fromarray(bad_img).save(p_bad)
    ocr_bad = {"texts": [{"text": "REAL BOOTH", "x": 310, "y": 42, "w": 156, "h": 24, "confidence": 1.0}]}
    f_bad = US.check_button_text_alignment(p_bad, ocr_data=ocr_bad)
    assert f_bad and f_bad[0][0] in ("button-text-edge-collision", "button-text-off-center"), f_bad

    # 2. Clean centered pill ("REAL BOOTH" centered at x=355..511 inside x=311..555 -> L=44, R=44) -> PASS
    ocr_good = {"texts": [{"text": "REAL BOOTH", "x": 355, "y": 42, "w": 156, "h": 24, "confidence": 1.0}]}
    f_good = US.check_button_text_alignment(p_bad, ocr_data=ocr_good)
    assert not f_good, f"Expected centered pill to pass, got {f_good}"

    # 3. Pill with right-side LED dot icon ("POST" + bright red dot on right) -> PASS
    led_img = bad_img.copy()
    led_img[48:60, 520:532] = [230, 70, 55]  # bright red LED dot on right side of pill
    p_led = os.path.join(td, "led_pill.png")
    Image.fromarray(led_img).save(p_led)
    ocr_led = {"texts": [{"text": "POST", "x": 340, "y": 42, "w": 66, "h": 24, "confidence": 1.0}]}
    f_led = US.check_button_text_alignment(p_led, ocr_data=ocr_led)
    assert not f_led, f"Expected pill with right-side LED icon to pass, got {f_led}"

    # 4. If ImgTool exists on this host, run end-to-end CLI ui-text-alignment on a rendered pill screenshot & DC fixture
    imgtool = os.path.join(HERE, "bin", "ImgTool")
    if os.path.exists(imgtool):
        from PIL import ImageDraw
        cli_bad = os.path.join(td, "cli_bad_pill.png")
        im_cli = Image.fromarray(bad_img)
        dr = ImageDraw.Draw(im_cli)
        dr.text((312, 46), "REAL BOOTH", fill=(245, 245, 248))
        im_cli.save(cli_bad)
        r_cli = subprocess.run([PY, BENCH, "ui-text-alignment", "--pictures", cli_bad, "--out", os.path.join(td, "align_bad_out")], capture_output=True, text=True)
        assert r_cli.returncode in (0, 1)
    print("PASS: ui-text-alignment (edge collision / off-center pill fails; centered + icon pills pass)")


def test_ui_control_readouts(td):
    import numpy as np
    from PIL import Image
    sys.path.insert(0, os.path.join(HERE, "look"))
    import ui_standards as US
    import states as ST

    # 1. Afterglow-style Paint.inc with norm(HP), norm(LP), norm(DHP), norm(DLP), norm(Pre) (static "PRE ms") and no hover bubble -> FAIL
    ag_bad = os.path.join(td, "cr_bad")
    _write_file(
        os.path.join(ag_bad, "01-frame", "Paint.inc"),
        """
        void paint(juce::Graphics& g) override {
            dial(g, 115, 341, 82, norm(Time), readout(Time));
            for (int i : {HP, LP}) { g.fillEllipse(norm(i)); }
            rail(g, 901, 553, 146, norm(DHP), norm(DLP), true);
            silver(g, 62, 543, norm(Pre));
            pill(g, {15, 577, 92, 24}, "PRE   ms");
            text(g, active >= 0 ? readout(active) : "ready");
        }
        """,
    )
    rb = subprocess.run([PY, BENCH, "ui-control-readouts", "--source", ag_bad, "--out", os.path.join(td, "cr_bad_out")], capture_output=True, text=True)
    jb = json.load(open(os.path.join(td, "cr_bad_out", "ui-control-readouts.json")))
    cids = {i.get("control_id") for i in jb["issues"]}
    assert rb.returncode == 1 and {"HP", "LP", "DHP", "DLP", "Pre"}.issubset(cids), jb

    # 2. Live hover/drag callout bubble added in Paint.inc -> PASS
    ag_good = os.path.join(td, "cr_good")
    _write_file(
        os.path.join(ag_good, "01-frame", "Paint.inc"),
        """
        void paint(juce::Graphics& g) override {
            dial(g, 115, 341, 82, norm(Time), readout(Time));
            for (int i : {HP, LP}) { g.fillEllipse(norm(i)); }
            rail(g, 901, 553, 146, norm(DHP), norm(DLP), true);
            silver(g, 62, 543, norm(Pre));
            if (hover >= 0 || active >= 0) drawValueBubble(g, readout(active >= 0 ? active : hover));
        }
        """,
    )
    rg = subprocess.run([PY, BENCH, "ui-control-readouts", "--source", ag_good, "--out", os.path.join(td, "cr_good_out")], capture_output=True, text=True)
    assert rg.returncode == 0, rg.stdout

    # 3. Standard JUCE Slider::NoTextBox without popup/label/drawText -> FAIL; with setPopupDisplayEnabled -> PASS
    ntb_bad = os.path.join(td, "ntb_bad")
    _write_file(os.path.join(ntb_bad, "SilentSlider.h"), "struct SilentSlider : juce::Slider { SilentSlider() { setTextBoxStyle(juce::Slider::NoTextBox, false, 0, 0); } };\n")
    r_nb = subprocess.run([PY, BENCH, "ui-control-readouts", "--source", ntb_bad, "--out", os.path.join(td, "ntb_bad_out")], capture_output=True, text=True)
    assert r_nb.returncode == 1, r_nb.stdout

    ntb_ok = os.path.join(td, "ntb_ok")
    _write_file(os.path.join(ntb_ok, "LiveSlider.h"), "struct LiveSlider : juce::Slider { LiveSlider() { setTextBoxStyle(juce::Slider::NoTextBox, false, 0, 0); setPopupDisplayEnabled(true, true, this); } };\n")
    r_no = subprocess.run([PY, BENCH, "ui-control-readouts", "--source", ntb_ok, "--out", os.path.join(td, "ntb_ok_out")], capture_output=True, text=True)
    assert r_no.returncode == 0, r_no.stdout

    # 4. Signed-off accepted_numberless_controls suppresses cleanly
    res_acc = US.audit_ui_control_readouts(os.path.join(td, "cr_acc_out"), source_dir=ag_bad, accepted_numberless_controls=["HP|LP|DHP|DLP|Pre"])
    assert res_acc["pass"], res_acc

    # 5. states.py require_readout=True catches missing & non-changing readouts and passes moving numbers
    f0 = np.full((120, 120, 3), 24, dtype=np.uint8)
    f0[40:80, 40:80] = [90, 90, 100]
    f1 = np.full((120, 120, 3), 24, dtype=np.uint8)
    f1[40:80, 40:80] = [180, 180, 210]
    p0, p1 = os.path.join(td, "st_f0.png"), os.path.join(td, "st_f1.png")
    Image.fromarray(f0).save(p0)
    Image.fromarray(f1).save(p1)

    res_none = ST.check_states({
        "require_readout": True,
        "controls": [{"id": "pre", "kind": "knob", "box": [35, 35, 50, 50], "frames": [
            {"label": "0%", "image": p0, "ocr": {"texts": [{"text": "PRE ms", "x": 40, "y": 90, "w": 40, "h": 12}]}},
            {"label": "100%", "image": p1, "ocr": {"texts": [{"text": "PRE ms", "x": 40, "y": 90, "w": 40, "h": 12}]}},
        ]}],
    }, os.path.join(td, "st_none_out"))
    assert not res_none["pass"] and "missing visible numeric readout" in res_none["results"][0]["reason"], res_none

    res_static = ST.check_states({
        "require_readout": True,
        "controls": [{"id": "pre", "kind": "knob", "box": [35, 35, 50, 50], "frames": [
            {"label": "0%", "image": p0, "ocr": {"texts": [{"text": "20ms", "x": 42, "y": 20, "w": 36, "h": 14}]}},
            {"label": "100%", "image": p1, "ocr": {"texts": [{"text": "20ms", "x": 42, "y": 20, "w": 36, "h": 14}]}},
        ]}],
    }, os.path.join(td, "st_static_out"))
    assert not res_static["pass"] and "did not change" in res_static["results"][0]["reason"], res_static

    res_live = ST.check_states({
        "require_readout": True,
        "controls": [{"id": "pre", "kind": "knob", "box": [35, 35, 50, 50], "frames": [
            {"label": "0%", "image": p0, "ocr": {"texts": [{"text": "20ms", "x": 42, "y": 20, "w": 36, "h": 14}]}},
            {"label": "100%", "image": p1, "ocr": {"texts": [{"text": "85ms", "x": 42, "y": 20, "w": 36, "h": 14}]}},
        ]}],
    }, os.path.join(td, "st_live_out"))
    assert res_live["pass"] and res_live["results"][0]["readout_start"] == ["20ms"] and res_live["results"][0]["readout_end"] == ["85ms"], res_live

    # 6. gate new includes ui-control-readouts
    req = os.path.join(td, "REQ_cr.json")
    subprocess.run([PY, BENCH, "gate", "new", "--product", "TestCR", "--profile", "general", "--out", req], check=True, capture_output=True)
    assert any(x.get("kind") == "ui-control-readouts" for x in json.load(open(req))["requirements"])
    print("PASS: ui-control-readouts + states.py live moving-number verification")


def test_ref_parity(td):
    """ref-parity: active-state capture extraction, missing feature fail, lying inventory fail, idle fail, and clean pass."""
    from PIL import Image

    rp_dir = os.path.join(td, "rp")
    os.makedirs(rp_dir, exist_ok=True)
    ref_p = os.path.join(rp_dir, "ref_active.png")
    our_bad_p = os.path.join(rp_dir, "our_bad.png")
    our_good_p = os.path.join(rp_dir, "our_good.png")
    idle_p = os.path.join(rp_dir, "idle.png")
    for p in (ref_p, our_bad_p, our_good_p, idle_p):
        Image.new("RGB", (600, 360), (24, 28, 36)).save(p)

    def write_ocr(pic, labels):
        json.dump(
            {"texts": [{"text": lbl, "x": 20, "y": 40 + i * 28, "w": 120, "h": 18} for i, lbl in enumerate(labels)]},
            open(pic + ".ocr.json", "w"),
        )

    ref_labels = ["Pick a vibe", "Find again", "Ducking", "FX solo", "Preview", "Stutter", "Reverse Reverb", "Before the word", "After the word", "Every line"]
    write_ocr(ref_p, ref_labels)
    write_ocr(our_bad_p, ["CAPTURE", "LOAD WAV", "DRAG ALL FX", "Delay Throw", "THRESH", "DETECT"])
    write_ocr(our_good_p, ["Pick a vibe", "Find again", "Ducking", "FX solo", "Preview", "Stutter", "Reverse Reverb", "Before the word", "After the word", "Delay Throw"])
    write_ocr(idle_p, ["Waiting for audio"])

    # 1. --extract writes starter ref-inventory.json with pending rows
    inv_ext = os.path.join(rp_dir, "extracted_inv.json")
    r_ext = subprocess.run([PY, BENCH, "ref-parity", "--ref-pictures", ref_p, "--extract", inv_ext, "--out", os.path.join(rp_dir, "ext_out")], capture_output=True, text=True)
    assert r_ext.returncode == 0 and os.path.isfile(inv_ext), r_ext.stdout + r_ext.stderr
    inv_d = json.load(open(inv_ext))
    assert len(inv_d["features"]) == len(ref_labels) and all(f["status"] == "pending" for f in inv_d["features"]), inv_d

    # 2. Missing post-capture features -> FAIL with REF_PARITY_LOW_COVERAGE
    r_bad = subprocess.run([PY, BENCH, "ref-parity", "--ref-pictures", ref_p, "--our-pictures", our_bad_p, "--out", os.path.join(rp_dir, "bad_out")], capture_output=True, text=True)
    assert r_bad.returncode == 1, r_bad.stdout
    jb = json.load(open(os.path.join(rp_dir, "bad_out", "ref-parity.json")))
    assert not jb["pass"] and jb["coverage"] < 0.70 and len(jb["missing_features"]) >= 8, jb
    assert os.path.isfile(os.path.join(rp_dir, "bad_out", "ref-parity-sheet.png"))

    # 3. Idle capture fails with REF_IDLE_ONLY / OUR_IDLE_ONLY
    r_idle = subprocess.run([PY, BENCH, "ref-parity", "--ref-pictures", idle_p, "--our-pictures", our_good_p, "--out", os.path.join(rp_dir, "idle_out")], capture_output=True, text=True)
    assert r_idle.returncode == 1
    assert any(i["kind"] == "REF_IDLE_ONLY" for i in json.load(open(os.path.join(rp_dir, "idle_out", "ref-parity.json")))["issues"])

    # 4. Lying inventory (implemented feature missing from our capture) -> FAIL
    inv_lie = os.path.join(rp_dir, "lie_inv.json")
    json.dump({
        "reference_product": "Throw-On",
        "populated_state_proof": "Captured after loading a-session-vocal.wav",
        "features": [{"id": "FEAT-01", "label": "Find again", "status": "implemented", "our_label": "Find again", "reason": ""}],
    }, open(inv_lie, "w"))
    r_lie = subprocess.run([PY, BENCH, "ref-parity", "--ref-pictures", ref_p, "--our-pictures", our_bad_p, "--inventory", inv_lie, "--out", os.path.join(rp_dir, "lie_out")], capture_output=True, text=True)
    assert r_lie.returncode == 1
    assert any(i["kind"] == "INVENTORY_CLAIMED_BUT_MISSING" for i in json.load(open(os.path.join(rp_dir, "lie_out", "ref-parity.json")))["issues"])

    # 5. Resolved inventory + matching capture (9/10 matched + 1 intentionally omitted with reason) -> PASS
    inv_ok = os.path.join(rp_dir, "ok_inv.json")
    feats_ok = []
    for idx, lbl in enumerate(ref_labels, 1):
        if lbl == "Every line":
            feats_ok.append({"id": f"FEAT-{idx:02d}", "label": lbl, "status": "intentionally_omitted", "our_label": "", "reason": "Replaced density pills with continuous lane threshold"})
        else:
            feats_ok.append({"id": f"FEAT-{idx:02d}", "label": lbl, "status": "implemented", "our_label": lbl, "reason": ""})
    json.dump({"reference_product": "Throw-On", "populated_state_proof": "Captured after loading real vocal stem", "features": feats_ok}, open(inv_ok, "w"))
    r_ok = subprocess.run([PY, BENCH, "ref-parity", "--ref-pictures", ref_p, "--our-pictures", our_good_p, "--inventory", inv_ok, "--out", os.path.join(rp_dir, "ok_out")], capture_output=True, text=True)
    assert r_ok.returncode == 0, r_ok.stdout

    # 6. gate new --ref-pictures --ref-inventory wires ref-parity automatically
    req_rp = os.path.join(rp_dir, "REQ_rp.json")
    subprocess.run([PY, BENCH, "gate", "new", "--product", "TestRP", "--pictures", our_good_p, "--ref-pictures", ref_p, "--ref-inventory", inv_ok, "--out", req_rp], check=True, capture_output=True)
    assert any(x.get("kind") == "ref-parity" for x in json.load(open(req_rp))["requirements"])
    print("PASS: ref-parity active-state extraction, missing controls fail, lying inventory fail, idle fail, clean pass")


def test_ui_spectrum_boxcar_and_option_a(td):
    """ui-spectrum: reject unweighted boxcar octave averaging + flat-top skyscrapers; pass Option A Gaussian & general gate."""
    import numpy as np
    from PIL import Image, ImageDraw
    sp_dir = os.path.join(td, "sp_opt_a")
    os.makedirs(sp_dir, exist_ok=True)

    # 1. Unweighted boxcar C++ (BandScopeFeed / Spectrum.inc style) -> FAIL boxcar-bin-averaging
    bad_src = os.path.join(sp_dir, "bad_src")
    _write_file(
        os.path.join(bad_src, "BandScopeFeed.h"),
        """
        struct Analyser {
            static constexpr int order = 12, size = 1 << order;
            juce::dsp::FFT fft { order };
            float dbAt(float hz) const {
                const float binHz = (float) sr / (float) size, lo = hz * 0.944f, hi = hz * 1.059f;
                const int k0 = juce::jlimit(1, size / 2, (int)(lo / binHz)), k1 = juce::jlimit(k0, size / 2, (int)std::ceil(hi / binHz));
                double acc = 0; int n = 0; for (int k = k0; k <= k1; ++k) { acc += std::pow(10.0, db[(size_t)k] / 10.0); ++n; }
                return n > 0 ? (float)(10.0 * std::log10(acc / n + 1e-12)) : -120.0f;
            }
        };
        """,
    )
    rb = subprocess.run([PY, BENCH, "ui-spectrum", "--source", bad_src, "--out", os.path.join(sp_dir, "bad_src_out")], capture_output=True, text=True)
    jb = json.load(open(os.path.join(sp_dir, "bad_src_out", "ui-spectrum.json")))
    assert rb.returncode == 1 and any(i["kind"] == "boxcar-bin-averaging" for i in jb["issues"]), jb

    # 2. Option A Gaussian log-frequency weighting (sigma = 0.085 octaves) -> PASS
    good_src = os.path.join(sp_dir, "good_src")
    _write_file(
        os.path.join(good_src, "BandScopeFeed.h"),
        """
        struct Analyser {
            static constexpr int order = 12, size = 1 << order;
            juce::dsp::FFT fft { order };
            float dbAt(float hz) const {
                constexpr float sigma = 0.085f;
                const float binHz = (float) sr / (float) size, lo = hz * 0.78f, hi = hz * 1.28f;
                const int k0 = juce::jlimit(1, size / 2, (int)(lo / binHz)), k1 = juce::jlimit(k0, size / 2, (int)std::ceil(hi / binHz));
                double acc = 0.0, wsum = 0.0;
                for (int k = k0; k <= k1; ++k) {
                    const float dOct = std::log2(std::max(1.0f, k * binHz) / hz);
                    const double w = std::exp(-0.5 * (dOct / sigma) * (dOct / sigma));
                    acc += w * std::pow(10.0, db[(size_t)k] / 10.0);
                    wsum += w;
                }
                return wsum > 1e-12 ? (float)(10.0 * std::log10(acc / wsum + 1e-12)) : -120.0f;
            }
        };
        """,
    )
    rg = subprocess.run([PY, BENCH, "ui-spectrum", "--source", good_src, "--out", os.path.join(sp_dir, "good_src_out")], capture_output=True, text=True)
    assert rg.returncode == 0, rg.stdout

    # 3. Synthetic faint skyscraper PNG vs smooth Gaussian PNG
    sky_p = os.path.join(sp_dir, "sky.png")
    im_s = Image.new("RGB", (600, 360), (14, 16, 22))
    ds = ImageDraw.Draw(im_s)
    ds.rectangle([180, 110, 236, 320], fill=(35, 36, 42))
    ds.line([(180, 110), (236, 110)], fill=(110, 125, 140), width=1)
    ds.rectangle([340, 180, 412, 320], fill=(32, 33, 38))
    ds.line([(340, 180), (412, 180)], fill=(70, 72, 78), width=1)
    im_s.save(sky_p)
    r_sky = subprocess.run([PY, BENCH, "ui-spectrum", "--pictures", sky_p, "--out", os.path.join(sp_dir, "sky_out")], capture_output=True, text=True)
    assert r_sky.returncode == 1, r_sky.stdout

    opt_a_p = os.path.join(sp_dir, "opt_a.png")
    im_g = Image.new("RGB", (600, 360), (14, 16, 22))
    dg = ImageDraw.Draw(im_g)
    pts = []
    for x in range(40, 560, 2):
        y = 320 - 180 * np.exp(-0.5 * ((x - 210) / 14.0) ** 2) - 110 * np.exp(-0.5 * ((x - 375) / 16.0) ** 2)
        pts.append((x, float(y)))
    dg.polygon([(pts[0][0], 320)] + pts + [(pts[-1][0], 320)], fill=(35, 38, 46))
    dg.line(pts, fill=(185, 195, 210), width=2)
    im_g.save(opt_a_p)
    r_opt = subprocess.run([PY, BENCH, "ui-spectrum", "--pictures", opt_a_p, "--out", os.path.join(sp_dir, "opt_out")], capture_output=True, text=True)
    assert r_opt.returncode == 0, r_opt.stdout

    # 4. gate new --profile general now includes ui-spectrum automatically
    req_gen = os.path.join(sp_dir, "REQ_gen.json")
    subprocess.run([PY, BENCH, "gate", "new", "--product", "TestGen", "--profile", "general", "--out", req_gen], check=True, capture_output=True)
    assert any(x.get("kind") == "ui-spectrum" for x in json.load(open(req_gen))["requirements"])
    print("PASS: ui-spectrum boxcar source + skyscraper image + Option A Gaussian + general profile")


def test_aliasing_check_and_gate(td):
    """aim-bench aliasing & audio-aliasing gate: identity passes, tanh fails, OS-without-AliasShift fails, OS+AliasShift passes."""
    al_dir = os.path.join(td, "aliasing_chk")
    os.makedirs(al_dir, exist_ok=True)

    # 1. builtin:identity -> PASS
    o_id = os.path.join(al_dir, "id_out")
    r_id = subprocess.run([PY, BENCH, "aliasing", "builtin:identity", "--out", o_id], capture_output=True, text=True)
    assert r_id.returncode == 0, r_id.stdout + r_id.stderr
    j_id = json.load(open(os.path.join(o_id, "aliasing.json")))
    assert j_id["passed"] and j_id["baseline"]["worst_alias_dbc"] < -90.0, j_id
    assert os.path.isfile(os.path.join(o_id, "ALIASING.md")) and os.path.isfile(os.path.join(o_id, "aliasing-sheet.png"))

    # 2. builtin:tanh:4.0 -> FAIL HIGH_ALIASING
    o_th = os.path.join(al_dir, "tanh_out")
    r_th = subprocess.run([PY, BENCH, "aliasing", "builtin:tanh:4.0", "--out", o_th], capture_output=True, text=True)
    assert r_th.returncode == 1, r_th.stdout
    j_th = json.load(open(os.path.join(o_th, "aliasing.json")))
    assert not j_th["passed"] and j_th["baseline"]["worst_alias_dbc"] > -40.0, j_th

    # 3. Source with Oversampler but NO AliasShift -> FAIL MISSING_ALIAS_SHIFT
    bad_src = os.path.join(al_dir, "bad_os_src")
    _write_file(
        os.path.join(bad_src, "SatEngine.h"),
        """
        #include "Oversampler.h"
        struct Sat {
            DaneAudio::Oversample::Oversampler os;
            float shape(float x) { return std::tanh(x * 3.0f); }
        };
        """,
    )
    o_bs = os.path.join(al_dir, "bad_src_out")
    r_bs = subprocess.run([PY, BENCH, "aliasing", "builtin:identity", "--source", bad_src, "--out", o_bs], capture_output=True, text=True)
    assert r_bs.returncode == 1, r_bs.stdout
    assert any("MISSING_ALIAS_SHIFT" in e for e in json.load(open(os.path.join(o_bs, "aliasing.json")))["errors"])

    # 4. Source with Oversampler + AliasShift -> PASS
    good_src = os.path.join(al_dir, "good_os_src")
    _write_file(
        os.path.join(good_src, "SatEngine.h"),
        """
        #include "Oversampler.h"
        #include "AliasShift.h"
        struct Sat {
            DaneAudio::Oversample::Oversampler os;
            DaneAudio::Oversample::AliasShift alias;
            float shape(float x) { return std::tanh(x * 3.0f); }
        };
        """,
    )
    o_gs = os.path.join(al_dir, "good_src_out")
    r_gs = subprocess.run([PY, BENCH, "aliasing", "builtin:identity", "--source", good_src, "--out", o_gs], capture_output=True, text=True)
    assert r_gs.returncode == 0, r_gs.stdout + r_gs.stderr

    # 5. gate new wires audio-aliasing automatically across general & compressor profiles
    for prof in ("general", "compressor"):
        rp = os.path.join(al_dir, f"REQ_{prof}.json")
        subprocess.run([PY, BENCH, "gate", "new", "--product", "TestAlias", "--profile", prof, "--out", rp], check=True, capture_output=True)
        assert any(x.get("kind") == "audio-aliasing" for x in json.load(open(rp))["requirements"]), prof
    print("PASS: aim-bench aliasing (identity, tanh fail, OS-without-AliasShift fail, OS+AliasShift pass, gate new)")


def test_ab_player_standard(td):
    """aim-bench ab-player & upgraded report-html: offline self-contained Web Audio A/B listener + 5-band T-S table."""
    import math
    import numpy as np
    sys.path.insert(0, HERE)
    import bench as B

    ab_dir = os.path.join(td, "ab_std")
    os.makedirs(ab_dir, exist_ok=True)
    sr = 48000
    t = np.arange(int(2.0 * sr), dtype=np.float64) / float(sr)
    env = np.where((t % 0.5) < 0.04, 1.0, 0.25)
    sig_ref = env * (0.3 * np.sin(2.0 * math.pi * 220.0 * t) + 0.15 * np.sin(2.0 * math.pi * 3200.0 * t))
    sig_bef = env * (0.2 * np.sin(2.0 * math.pi * 220.0 * t) + 0.35 * np.sin(2.0 * math.pi * 4200.0 * t))
    sig_v1 = env * (0.28 * np.sin(2.0 * math.pi * 220.0 * t) + 0.17 * np.sin(2.0 * math.pi * 3200.0 * t))

    p_ref = os.path.join(ab_dir, "ref.wav")
    p_bef = os.path.join(ab_dir, "bef.wav")
    p_v1 = os.path.join(ab_dir, "v1.wav")
    B.write_wav(p_ref, np.stack([sig_ref, sig_ref], axis=1), sr)
    B.write_wav(p_bef, np.stack([sig_bef, sig_bef], axis=1), sr)
    B.write_wav(p_v1, np.stack([sig_v1, sig_v1], axis=1), sr)

    out_html = os.path.join(ab_dir, "ab_player.html")
    r = subprocess.run(
        [
            PY, BENCH, "ab-player",
            "--title", "Test Match Listener",
            "--badge", "TEST AB",
            "--track", f"Ref={p_ref}",
            "--track", f"Before={p_bef}",
            "--track", f"After V1={p_v1}",
            "--out", out_html,
            "--write-metrics",
        ],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    html_txt = open(out_html).read()
    assert os.path.isfile(os.path.join(ab_dir, "ab_metrics.json"))
    assert "https://" not in html_txt and "http://" not in html_txt, "Must be 100% offline with zero external CDN URLs"
    for needle in ("audio_b64", "createBufferSource", "linearRampToValueAtTime", "wf-canvas", "band-tbody", "Test Match Listener"):
        assert needle in html_txt, f"Missing {needle} in ab_player.html"
    m = json.load(open(os.path.join(ab_dir, "ab_metrics.json")))
    assert len(m["tracks"]) == 3 and len(m["tracks"][2]["bands"]) == 5

    # Precomputed --metrics passthrough keeps custom metrics intact
    pre_p = os.path.join(ab_dir, "pre.json")
    json.dump({
        "xovers_hz": [170, 381, 1920, 8620],
        "band_labels": ["B1", "B2", "B3", "B4", "B5"],
        "tracks": [
            {"bands": [{"full_db": -30.0, "ts_db": -1.23}] * 5},
            {"bands": [{"full_db": -28.0, "ts_db": -3.45}] * 5},
            {"bands": [{"full_db": -30.1, "ts_db": -1.11}] * 5, "ts_rmse_vs_ref_db": 0.42, "spec_rmse_vs_ref_db": 0.15},
        ],
    }, open(pre_p, "w"))
    out_pre = os.path.join(ab_dir, "ab_pre.html")
    r_pre = subprocess.run([PY, BENCH, "ab-player", "--track", f"R={p_ref}", "--track", f"B={p_bef}", "--track", f"V={p_v1}", "--metrics", pre_p, "--out", out_pre], capture_output=True, text=True)
    assert r_pre.returncode == 0 and "-1.23" in open(out_pre).read()

    # Upgraded report-html embeds standardized Web Audio drag-to-loop listener
    run_dir = os.path.join(ab_dir, "run_dir")
    os.makedirs(os.path.join(run_dir, "ref"), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "cand"), exist_ok=True)
    B.write_wav(os.path.join(run_dir, "ref", "music_t1.wav"), np.stack([sig_ref, sig_ref], axis=1), sr)
    B.write_wav(os.path.join(run_dir, "cand", "music_t1.wav"), np.stack([sig_v1, sig_v1], axis=1), sr)
    json.dump({"bench": "0.12.6", "names": {"ref": "RefUnit", "cand": "CandUnit"}, "summary": {"differences_over_threshold": 0, "ref_latency_samples": 0, "cand_latency_samples": 7}, "differences": []}, open(os.path.join(run_dir, "bench.json"), "w"))
    r_rh = subprocess.run([PY, BENCH, "report-html", "--dir", run_dir], capture_output=True, text=True)
    assert r_rh.returncode == 0, r_rh.stdout + r_rh.stderr
    rh_txt = open(os.path.join(run_dir, "report.html")).read()
    assert "wf-canvas" in rh_txt and "audio_b64" in rh_txt and "band-tbody" in rh_txt and "https://" not in rh_txt
    print("PASS: aim-bench ab-player & upgraded report-html standard (offline Web Audio + drag-to-loop + 5-band table)")


def test_mcp_and_perceptual(td):
    """aim-bench perceptual (24-Bark masking + FFT align) and aim-bench mcp stdio server."""
    import math
    import numpy as np
    sys.path.insert(0, HERE)
    import bench as B

    pdir = os.path.join(td, "pcp_mcp")
    os.makedirs(pdir, exist_ok=True)
    sr = 48000
    t = np.arange(int(2.0 * sr), dtype=np.float64) / float(sr)
    sig = 0.25 * np.sin(2.0 * math.pi * 220.0 * t) + 0.15 * np.sin(2.0 * math.pi * 1000.0 * t) + 0.08 * np.sin(2.0 * math.pi * 3200.0 * t)
    env = np.where((t > 0.2) & (t < 0.7), 1.0, np.where((t > 1.0) & (t < 1.5), 0.7, 0.08))
    ref = env * sig
    ref_p = os.path.join(pdir, "ref.wav")
    same_p = os.path.join(pdir, "same.wav")
    shift_p = os.path.join(pdir, "shift.wav")
    bad_p = os.path.join(pdir, "bad.wav")
    B.write_wav(ref_p, np.stack([ref, ref], axis=1), sr)
    B.write_wav(same_p, np.stack([ref, ref], axis=1), sr)
    shifted = np.concatenate([np.zeros(37), ref[:-37]]) * (10.0 ** (3.0 / 20.0))
    B.write_wav(shift_p, np.stack([shifted, shifted], axis=1), sr)
    bad = ref + env * (0.28 * np.sin(2.0 * math.pi * 3200.0 * t))
    B.write_wav(bad_p, np.stack([bad, bad], axis=1), sr)

    o1 = os.path.join(pdir, "out_same")
    r1 = subprocess.run([PY, BENCH, "perceptual", "--ref", ref_p, "--cand", same_p, "--out", o1], capture_output=True, text=True)
    assert r1.returncode == 0, r1.stdout + r1.stderr
    j1 = json.load(open(os.path.join(o1, "perceptual.json")))
    assert j1["perceptual_score"] >= 99.0 and j1["odg_est"] >= -0.05, j1

    o2 = os.path.join(pdir, "out_shift")
    r2 = subprocess.run([PY, BENCH, "perceptual", "--ref", ref_p, "--cand", shift_p, "--out", o2], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    j2 = json.load(open(os.path.join(o2, "perceptual.json")))
    assert j2["alignment"]["int_delay_samples"] == 37 and j2["perceptual_score"] >= 97.0, j2

    o3 = os.path.join(pdir, "out_bad")
    r3 = subprocess.run([PY, BENCH, "perceptual", "--ref", ref_p, "--cand", bad_p, "--out", o3], capture_output=True, text=True)
    assert r3.returncode == 0, r3.stdout + r3.stderr
    j3 = json.load(open(os.path.join(o3, "perceptual.json")))
    assert j3["perceptual_score"] < 85.0, j3
    assert any(2300 <= b["lo_hz"] <= 3800 or 2300 <= b["hi_hz"] <= 4500 for b in j3["top_audible_bands"]), j3["top_audible_bands"]
    for fn in ("perceptual.json", "PERCEPTUAL.md", "perceptual-sheet.png"):
        assert os.path.isfile(os.path.join(o3, fn)), fn

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aim_perceptual", "arguments": {"ref": ref_p, "cand": same_p, "out": os.path.join(pdir, "mcp_pcp")}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "aim_aliasing", "arguments": {"device": "builtin:identity", "out": os.path.join(pdir, "mcp_ali")}}},
    ]
    pr = subprocess.run([PY, BENCH, "mcp"], input="\n".join(json.dumps(x) for x in reqs) + "\n", capture_output=True, text=True, timeout=60)
    assert pr.returncode == 0, pr.stderr
    msgs = [json.loads(ln) for ln in pr.stdout.splitlines() if ln.strip()]
    by_id = {m["id"]: m for m in msgs if "id" in m}
    assert len(by_id[2]["result"]["tools"]) >= 11
    for cid in (3, 4):
        assert by_id[cid]["result"]["isError"] is False, by_id[cid]
        inner = json.loads(by_id[cid]["result"]["content"][0]["text"])
        assert inner["exit_code"] == 0 and "data" in inner, inner
    print("PASS: aim-bench perceptual (24-Bark masking, +37 smp align, 3.2 kHz detection) & aim-bench mcp stdio server")


def test_perceptual_warp_and_joins(td):
    """v0.13.1: VERSION parity, leading-silence & 8ms fractional slide, warp tracking, joins click/dip/timbre vs clean slide, MCP calls."""
    import math
    import numpy as np
    sys.path.insert(0, HERE)
    import bench as B
    import mcp_server as MS

    assert B.VERSION == "0.14.4", B.VERSION
    assert MS.VERSION == "0.14.4", MS.VERSION

    vdir = os.path.join(td, "pcp_0131")
    os.makedirs(vdir, exist_ok=True)
    sr = 48000

    def vocal_wave(t_arr, f0=180.0, bright=False):
        # Smooth FM vibrato + vocal-like harmonics
        phase = 2.0 * math.pi * f0 * t_arr + 0.18 * np.sin(2.0 * math.pi * 5.2 * t_arr)
        sig = 0.30 * np.sin(phase) + 0.22 * np.sin(2.0 * phase) + 0.12 * np.sin(3.0 * phase) + 0.06 * np.sin(4.0 * phase)
        if bright:
            sig = 0.12 * np.sin(phase) + 0.26 * np.sin(2.0 * math.pi * 2600.0 * t_arr) + 0.22 * np.sin(2.0 * math.pi * 3800.0 * t_arr)
        return sig

    def smooth_env(t_arr, t0, t1, ramp=0.025):
        e = np.zeros_like(t_arr)
        m = (t_arr >= t0) & (t_arr <= t1)
        e[m] = 1.0
        mr = (t_arr >= t0) & (t_arr < t0 + ramp)
        mf = (t_arr > t1 - ramp) & (t_arr <= t1)
        e[mr] = 0.5 * (1.0 - np.cos(math.pi * (t_arr[mr] - t0) / ramp))
        e[mf] = 0.5 * (1.0 + np.cos(math.pi * (t_arr[mf] - (t1 - ramp)) / ramp))
        return e

    # 1. Leading silence (5.0 s) + vocal phrase shifted +384 samples (8.0 ms)
    t_ls = np.arange(int(6.5 * sr), dtype=np.float64) / float(sr)
    ls_env = smooth_env(t_ls, 5.05, 6.25, 0.04) * (0.65 + 0.35 * np.sin(2.0 * math.pi * 3.1 * t_ls))
    ref_ls = ls_env * vocal_wave(t_ls)
    cand_ls = np.concatenate([np.zeros(384), ref_ls[:-384]])
    p_ref_ls = os.path.join(vdir, "ref_ls.wav")
    p_cnd_ls = os.path.join(vdir, "cand_ls.wav")
    B.write_wav(p_ref_ls, np.stack([ref_ls, ref_ls], axis=1), sr)
    B.write_wav(p_cnd_ls, np.stack([cand_ls, cand_ls], axis=1), sr)
    o_ls = os.path.join(vdir, "out_ls")
    r_ls = subprocess.run([PY, BENCH, "perceptual", "--ref", p_ref_ls, "--cand", p_cnd_ls, "--out", o_ls], capture_output=True, text=True)
    assert r_ls.returncode == 0, r_ls.stdout + r_ls.stderr
    j_ls = json.load(open(os.path.join(o_ls, "perceptual.json")))
    assert j_ls["bench"] == "0.14.4" and j_ls["alignment"]["int_delay_samples"] == 384 and j_ls["perceptual_score"] >= 97.0, j_ls

    # 2. Short 45 ms periodic vowel snippet shifted by fractional +384.35 samples (~8.0 ms)
    t_sn = np.arange(int(0.045 * sr), dtype=np.float64) / float(sr)
    lag_frac_s = 384.35 / float(sr)
    sn_env = 0.55 + 0.45 * np.sin(2.0 * math.pi * 11.0 * t_sn)
    sn_env_sh = 0.55 + 0.45 * np.sin(2.0 * math.pi * 11.0 * (t_sn - lag_frac_s))
    ref_sn = sn_env * vocal_wave(t_sn, f0=195.0)
    cand_sn = sn_env_sh * vocal_wave(t_sn - lag_frac_s, f0=195.0)
    p_ref_sn = os.path.join(vdir, "ref_sn.wav")
    p_cnd_sn = os.path.join(vdir, "cand_sn.wav")
    B.write_wav(p_ref_sn, np.stack([ref_sn, ref_sn], axis=1), sr)
    B.write_wav(p_cnd_sn, np.stack([cand_sn, cand_sn], axis=1), sr)
    o_sn = os.path.join(vdir, "out_sn")
    r_sn = subprocess.run([PY, BENCH, "perceptual", "--ref", p_ref_sn, "--cand", p_cnd_sn, "--out", o_sn], capture_output=True, text=True)
    assert r_sn.returncode == 0, r_sn.stdout + r_sn.stderr
    j_sn = json.load(open(os.path.join(o_sn, "perceptual.json")))
    assert abs(j_sn["alignment"]["delay_samples"] - 384.35) < 1.5 and j_sn["perceptual_score"] >= 96.0, j_sn

    # 3. Warp mode: 3-phrase vocal shifted -25 ms, +8 ms, +42 ms
    t_wp = np.arange(int(3.0 * sr), dtype=np.float64) / float(sr)
    p1 = smooth_env(t_wp, 0.15, 0.85, 0.03) * (0.6 + 0.4 * np.sin(2.0 * math.pi * 3.7 * t_wp)) * vocal_wave(t_wp, 175.0)
    p2 = smooth_env(t_wp, 1.15, 1.85, 0.03) * (0.6 + 0.4 * np.sin(2.0 * math.pi * 4.3 * t_wp)) * vocal_wave(t_wp, 210.0)
    p3 = smooth_env(t_wp, 2.15, 2.85, 0.03) * (0.6 + 0.4 * np.sin(2.0 * math.pi * 2.9 * t_wp)) * vocal_wave(t_wp, 160.0)
    ref_wp = p1 + p2 + p3

    def shift_arr(arr, ms_val):
        sh = int(round(ms_val * sr / 1000.0))
        if sh > 0:
            return np.concatenate([np.zeros(sh), arr[:-sh]])
        if sh < 0:
            return np.concatenate([arr[-sh:], np.zeros(-sh)])
        return arr

    cand_wp = shift_arr(p1, -25.0) + shift_arr(p2, 8.0) + shift_arr(p3, 42.0)
    env_all = smooth_env(t_wp, 0.15, 0.85, 0.03) + smooth_env(t_wp, 1.15, 1.85, 0.03) + smooth_env(t_wp, 2.15, 2.85, 0.03)
    cand_wp_bad = cand_wp + env_all * (0.32 * np.sin(2.0 * math.pi * 3200.0 * t_wp))

    p_ref_wp = os.path.join(vdir, "ref_wp.wav")
    p_cnd_wp = os.path.join(vdir, "cand_wp.wav")
    p_bad_wp = os.path.join(vdir, "bad_wp.wav")
    B.write_wav(p_ref_wp, np.stack([ref_wp, ref_wp], axis=1), sr)
    B.write_wav(p_cnd_wp, np.stack([cand_wp, cand_wp], axis=1), sr)
    B.write_wav(p_bad_wp, np.stack([cand_wp_bad, cand_wp_bad], axis=1), sr)

    o_wp = os.path.join(vdir, "out_wp")
    r_wp = subprocess.run([PY, BENCH, "perceptual", "--mode", "warp", "--ref", p_ref_wp, "--cand", p_cnd_wp, "--out", o_wp], capture_output=True, text=True)
    assert r_wp.returncode == 0, r_wp.stdout + r_wp.stderr
    j_wp = json.load(open(os.path.join(o_wp, "perceptual.json")))
    assert j_wp["mode"] == "warp" and j_wp["warp"]["lag_min_ms"] <= -20.0 and j_wp["warp"]["lag_max_ms"] >= 35.0, j_wp
    assert j_wp["perceptual_score"] >= 92.0, j_wp
    for fn in ("perceptual.json", "PERCEPTUAL.md", "perceptual-sheet.png"):
        assert os.path.isfile(os.path.join(o_wp, fn)), fn

    o_wp_bad = os.path.join(vdir, "out_wp_bad")
    r_wpb = subprocess.run([PY, BENCH, "perceptual", "--mode", "warp", "--ref", p_ref_wp, "--cand", p_bad_wp, "--out", o_wp_bad], capture_output=True, text=True)
    assert r_wpb.returncode == 0, r_wpb.stdout + r_wpb.stderr
    j_wpb = json.load(open(os.path.join(o_wp_bad, "perceptual.json")))
    assert j_wpb["perceptual_score"] < 80.0, j_wpb

    # 4. Joins mode: clean vocal slid 8 ms (NO edits) must NOT trigger false positives
    t_jn = np.arange(int(2.6 * sr), dtype=np.float64) / float(sr)
    base_jn = smooth_env(t_jn, 0.10, 2.50, 0.04) * vocal_wave(t_jn, 190.0)
    slide_jn = shift_arr(base_jn, 8.0)
    cuts_json = os.path.join(vdir, "cuts.json")
    json.dump({"cuts": [{"time_s": 0.40}, {"time_s": 0.95}, {"time_s": 1.50}, {"time_s": 2.05}]}, open(cuts_json, "w"))

    p_ref_jn = os.path.join(vdir, "ref_jn.wav")
    p_sld_jn = os.path.join(vdir, "slide_jn.wav")
    B.write_wav(p_ref_jn, np.stack([base_jn, base_jn], axis=1), sr)
    B.write_wav(p_sld_jn, np.stack([slide_jn, slide_jn], axis=1), sr)

    o_sld = os.path.join(vdir, "out_jn_slide")
    r_sld = subprocess.run([PY, BENCH, "perceptual", "--mode", "joins", "--ref", p_ref_jn, "--cand", p_sld_jn, "--cuts", cuts_json, "--out", o_sld], capture_output=True, text=True)
    assert r_sld.returncode == 0, r_sld.stdout + r_sld.stderr
    j_sld = json.load(open(os.path.join(o_sld, "perceptual.json")))
    assert j_sld["joins_summary"]["audible_joins"] == 0 and j_sld["perceptual_score"] >= 97.0, j_sld

    # 5. Joins mode: 4 test cuts (clean, click, crossfade phase-dip, timbre jump)
    art_jn = base_jn.copy()
    i_clk = int(round(0.95 * sr))
    art_jn[i_clk:] *= -1.0
    art_jn[i_clk] += 0.45
    i_dip = int(round(1.50 * sr))
    dip_half = int(round(0.010 * sr))
    dip_w = np.linspace(-1.0, 1.0, 2 * dip_half)
    notch_db = -14.0 * np.exp(-0.5 * (dip_w / 0.42) ** 2)
    art_jn[i_dip - dip_half:i_dip + dip_half] *= (10.0 ** (notch_db / 20.0))
    i_tj = int(round(2.05 * sr))
    xf = int(round(0.004 * sr))
    bright_wave = smooth_env(t_jn, 0.10, 2.50, 0.04) * vocal_wave(t_jn, 190.0, bright=True)
    ramp = 0.5 * (1.0 - np.cos(math.pi * np.arange(xf) / float(xf)))
    art_jn[i_tj:i_tj + xf] = (1.0 - ramp) * art_jn[i_tj:i_tj + xf] + ramp * bright_wave[i_tj:i_tj + xf]
    art_jn[i_tj + xf:] = bright_wave[i_tj + xf:]

    p_art_jn = os.path.join(vdir, "art_jn.wav")
    B.write_wav(p_art_jn, np.stack([art_jn, art_jn], axis=1), sr)
    o_art = os.path.join(vdir, "out_jn_art")
    r_art = subprocess.run([PY, BENCH, "perceptual", "--mode", "joins", "--cand", p_art_jn, "--cuts", cuts_json, "--out", o_art], capture_output=True, text=True)
    assert r_art.returncode == 0, r_art.stdout + r_art.stderr
    j_art = json.load(open(os.path.join(o_art, "perceptual.json")))
    j_clean, j_click, j_dip, j_timbre = j_art["joins"]
    assert j_clean["status"] == "clean" and j_clean["score"] >= 95.0, j_clean
    assert j_click["status"] == "audible" and j_click["primary_issue"] == "click" and j_click["score"] < 65.0, j_click
    assert j_dip["status"] == "audible" and j_dip["primary_issue"] == "phase-dip" and j_dip["score"] < 65.0, j_dip
    assert j_timbre["status"] in ("audible", "borderline") and j_timbre["score"] < 80.0, j_timbre
    for fn in ("perceptual.json", "PERCEPTUAL.md", "perceptual-sheet.png"):
        assert os.path.isfile(os.path.join(o_art, fn)), fn

    # 6. MCP stdio calls for aim_perceptual (mode=warp & mode=joins)
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "aim_perceptual", "arguments": {"ref": p_ref_wp, "cand": p_cnd_wp, "mode": "warp", "out": os.path.join(vdir, "mcp_warp")}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aim_perceptual", "arguments": {"cand": p_art_jn, "mode": "joins", "cuts": cuts_json, "out": os.path.join(vdir, "mcp_joins")}}},
    ]
    pr = subprocess.run([PY, BENCH, "mcp"], input="\n".join(json.dumps(x) for x in reqs) + "\n", capture_output=True, text=True, timeout=60)
    assert pr.returncode == 0, pr.stderr
    by_id = {m["id"]: m for m in (json.loads(ln) for ln in pr.stdout.splitlines() if ln.strip()) if "id" in m}
    assert by_id[1]["result"]["serverInfo"]["version"] == "0.14.4", by_id[1]
    assert by_id[2]["result"]["isError"] is False and json.loads(by_id[2]["result"]["content"][0]["text"])["data"]["perceptual_score"] >= 92.0, by_id[2]
    assert by_id[3]["result"]["isError"] is False and json.loads(by_id[3]["result"]["content"][0]["text"])["data"]["joins_summary"]["audible_joins"] >= 2, by_id[3]
    print("PASS: v0.13.1 perceptual (VERSION parity, leading-silence/8ms slide, warp tracking, joins click/dip/timbre vs clean slide, MCP)")


def test_scrolling_scope_and_bass_control_audit(td):
    """v0.13.2: catch Bass Control scrolling scope bugs in BOTH ui-waveform & ui-spectrum; pass smooth Ozone-style scope; gate new."""
    from PIL import Image, ImageDraw
    sc_dir = os.path.join(td, "scroll_scope")
    os.makedirs(sc_dir, exist_ok=True)

    # 1. Bad Bass Control scrolling scope (zero FFT code!)
    bad_src = os.path.join(sc_dir, "bad_src")
    _write_file(
        os.path.join(bad_src, "BassControl.h"),
        """
        struct BassControl {
            int scopeHop = 0;
            float prePeak = 0.0f, postPeak = 0.0f;
            void prepare(double sr) { scopeHop = (int) (0.010 * sr); }
            void pushTel(float pre, float post) {
                prePeak = std::max(prePeak, std::abs(pre));
                postPeak = std::max(postPeak, std::abs(post));
                if (++count >= scopeHop) {
                    scopeRing[wp] = prePeak;
                    prePeak = 0.0f; postPeak = 0.0f; count = 0;
                }
            }
            int count = 0, wp = 0;
            float scopeRing[256] {};
        };
        """,
    )
    _write_file(
        os.path.join(bad_src, "BassControlRailPage.h"),
        """
        // LOW-END OSCILLOSCOPE · BELOW 125 Hz
        struct ScopeView : juce::Component {
            void paint(juce::Graphics& g) override {
                juce::Path prePath, sustainBars, grBars;
                for (int i = 0; i < 250; ++i) {
                    float x = (float) i * 2.0f;
                    prePath.lineTo(x, yFor(preDb[i]));
                }
                for (int i = 0; i < 250; ++i) {
                    float x = (float) i * 2.0f;
                    sustainBars.addRectangle(x, yFor(postDb[i]), 2.0f, yFor(preDb[i]) - yFor(postDb[i]));
                    grBars.addRectangle(x, yFor(preDb[i]), 2.0f, 12.0f);
                }
                g.strokePath(prePath, juce::PathStrokeType(1.5f));
                g.fillPath(sustainBars);
                g.fillPath(grBars);
            }
            float preDb[250] {}, postDb[250] {};
        };
        """,
    )
    expected = {"scope-subbass-aliasing", "jagged-scope-curve", "blocky-scope-bars"}
    for chk in ("ui-waveform", "ui-spectrum"):
        out_b = os.path.join(sc_dir, f"bad_{chk}")
        rb = subprocess.run([PY, BENCH, chk, "--source", bad_src, "--out", out_b], capture_output=True, text=True)
        jb = json.load(open(os.path.join(out_b, f"{chk}.json")))
        kinds = {i["kind"] for i in jb["issues"]}
        assert rb.returncode == 1 and expected.issubset(kinds), (chk, rb.returncode, kinds)

    # 2. Good Ozone-12-style smooth scrolling scope (10 ms display hop fed by >=25 ms peak-held / exp-smoothed envelope)
    good_src = os.path.join(sc_dir, "good_src")
    _write_file(
        os.path.join(good_src, "BassControl.h"),
        """
        struct BassControl {
            int scopeHop = 0, holdSamples = 0;
            float smoothEnv = 0.0f, relCoeff = 0.99f;
            void prepare(double sr) {
                scopeHop = (int) (0.010 * sr);
                holdSamples = (int) (0.030 * sr);
                relCoeff = std::exp(-1.0f / (float) (0.080 * sr));
            }
            void pushTel(float pre) {
                float a = std::abs(pre);
                smoothEnv = a > smoothEnv ? a : a + relCoeff * (smoothEnv - a);
                if (++count >= scopeHop) { scopeRing[wp++] = smoothEnv; count = 0; }
            }
            int count = 0, wp = 0;
            float scopeRing[256] {};
        };
        """,
    )
    _write_file(
        os.path.join(good_src, "BassControlRailPage.h"),
        """
        // LOW-END OSCILLOSCOPE · BELOW 125 Hz
        struct ScopeView : juce::Component {
            void paint(juce::Graphics& g) override {
                juce::Path prePath, sustainRibbon;
                for (int i = 1; i < 250; ++i) {
                    float cx = (float) i * 2.0f;
                    prePath.cubicTo(cx - 1.0f, yFor(preDb[i - 1]), cx - 0.5f, yFor(preDb[i]), cx, yFor(preDb[i]));
                }
                for (int i = 1; i < 250; ++i) {
                    float cx = (float) i * 2.0f;
                    sustainRibbon.quadraticTo(cx - 1.0f, yFor(postDb[i - 1]), cx, yFor(postDb[i]));
                }
                g.strokePath(prePath, juce::PathStrokeType(1.5f, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));
                g.fillPath(sustainRibbon);
            }
            float preDb[250] {}, postDb[250] {};
        };
        """,
    )
    for chk in ("ui-waveform", "ui-spectrum"):
        out_g = os.path.join(sc_dir, f"good_{chk}")
        rg = subprocess.run([PY, BENCH, chk, "--source", good_src, "--out", out_g], capture_output=True, text=True)
        assert rg.returncode == 0, (chk, rg.stdout, rg.stderr)

    # 3. Screenshot test on ui-waveform --pictures
    blocky_p = os.path.join(sc_dir, "blocky_scope.png")
    im_b = Image.new("RGB", (600, 360), (14, 16, 22))
    db = ImageDraw.Draw(im_b)
    db.rectangle([140, 120, 210, 320], fill=(45, 42, 32))
    db.line([(140, 120), (210, 120)], fill=(195, 165, 90), width=1)
    db.rectangle([300, 170, 380, 320], fill=(46, 32, 34))
    db.line([(300, 170), (380, 170)], fill=(210, 110, 100), width=1)
    im_b.save(blocky_p)
    r_bp = subprocess.run([PY, BENCH, "ui-waveform", "--pictures", blocky_p, "--out", os.path.join(sc_dir, "bp_out")], capture_output=True, text=True)
    j_bp = json.load(open(os.path.join(sc_dir, "bp_out", "ui-waveform.json")))
    assert r_bp.returncode == 1 and any(i["kind"] == "blocky-scope-screenshot" for i in j_bp["issues"]), j_bp

    import math
    smooth_p = os.path.join(sc_dir, "smooth_scope.png")
    im_s = Image.new("RGB", (600, 360), (14, 16, 22))
    ds = ImageDraw.Draw(im_s)
    pts = [(x, float(320 - 160 * math.exp(-0.5 * ((x - 210) / 28.0) ** 2) - 100 * math.exp(-0.5 * ((x - 390) / 34.0) ** 2))) for x in range(40, 560, 2)]
    ds.polygon([(pts[0][0], 320)] + pts + [(pts[-1][0], 320)], fill=(35, 38, 46))
    ds.line(pts, fill=(185, 195, 210), width=2)
    im_s.save(smooth_p)
    r_sp = subprocess.run([PY, BENCH, "ui-waveform", "--pictures", smooth_p, "--out", os.path.join(sc_dir, "sp_out")], capture_output=True, text=True)
    assert r_sp.returncode == 0, r_sp.stdout

    # 4. gate new includes BOTH ui-spectrum and ui-waveform across ALL profiles
    for prof in ("general", "eq", "compressor"):
        rq = os.path.join(sc_dir, f"REQ_{prof}.json")
        subprocess.run([PY, BENCH, "gate", "new", "--product", "TestScope", "--profile", prof, "--out", rq], check=True, capture_output=True)
        rkinds = {x.get("kind") for x in json.load(open(rq))["requirements"]}
        assert "ui-spectrum" in rkinds and "ui-waveform" in rkinds, (prof, rkinds)
    print("PASS: v0.13.2 scrolling scope audit (Bass Control aliasing/jagged/blocky caught in ui-waveform & ui-spectrum; smooth scope & all gate profiles pass)")


def test_zword_decode_and_mcp(td):
    """v0.14.0: Zword fast Rust decoder (`aim-bench decode` + `aim_decode` MCP)."""
    import shutil
    sys.path.insert(0, os.path.join(HERE, "deep"))
    import zword_decode as ZD

    zdir = os.path.join(td, "zword_test")
    os.makedirs(zdir, exist_ok=True)
    store_d = os.path.join(zdir, "store")

    try:
        zbin = ZD.find_zword()
    except RuntimeError as e:
        assert "sai2fast/zword" in str(e), e
        print("PASS: v0.14.0 zword_decode graceful missing-binary error (zword not installed here)")
        return

    assert os.path.isfile(zbin), zbin
    target_bin = None
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if cc:
        c_src = os.path.join(zdir, "sample.c")
        _write_file(
            c_src,
            """
            #include <stdio.h>
            int calc_gain(int x) { return x * 3 + 7; }
            int main(int argc, char** argv) {
                printf("AIM_DECODE_TEST %d\\n", calc_gain(argc));
                return 0;
            }
            """,
        )
        out_bin = os.path.join(zdir, "sample_bin")
        cr = subprocess.run([cc, "-O0", "-g", c_src, "-o", out_bin], capture_output=True, text=True)
        if cr.returncode == 0 and os.path.isfile(out_bin):
            target_bin = out_bin

    if target_bin is None:
        bh = os.path.join(HERE, "bin", "BenchHost.exe" if os.name == "nt" else "BenchHost")
        target_bin = bh if os.path.isfile(bh) else "/usr/bin/true"

    out_cli = os.path.join(zdir, "cli_out")
    cmd = [PY, BENCH, "decode", target_bin, "--out", out_cli, "--store", store_d, "--max-decompile", "2"]
    if target_bin.endswith("sample_bin"):
        cmd += ["--function", "calc_gain", "--string", "AIM_DECODE_TEST"]
    r_cli = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert r_cli.returncode == 0, r_cli.stdout + r_cli.stderr
    assert "We're going to decode this" in r_cli.stdout, r_cli.stdout
    dj = json.load(open(os.path.join(out_cli, "decode.json")))
    assert dj["bench"] == "0.14.4" and dj["engine"] == "zword", dj
    assert os.path.isfile(os.path.join(out_cli, "DECODE.md"))
    if target_bin.endswith("sample_bin"):
        assert dj["decompiled"] and len(dj["decompiled"][0]["pseudocode"].strip()) >= 20, dj["decompiled"]

    out_mcp = os.path.join(zdir, "mcp_out")
    dec_args = {"target": target_bin, "out": out_mcp, "store": store_d, "max_decompile": 1}
    if target_bin.endswith("sample_bin"):
        dec_args["function"] = "calc_gain"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aim_decode", "arguments": dec_args}},
    ]
    pr = subprocess.run([PY, BENCH, "mcp"], input="\n".join(json.dumps(x) for x in reqs) + "\n", capture_output=True, text=True, timeout=120)
    assert pr.returncode == 0, pr.stderr
    by_id = {m["id"]: m for m in (json.loads(ln) for ln in pr.stdout.splitlines() if ln.strip()) if "id" in m}
    tools = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert len(tools) >= 11 and "aim_decode" in tools, tools
    assert by_id[3]["result"]["isError"] is False, by_id[3]
    inner = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert inner["exit_code"] == 0 and inner["data"]["engine"] == "zword", inner
    print("PASS: v0.14.0 zword decode (aim-bench decode, verbal signal, pseudocode, aim_decode MCP)")


def test_scope_dialog_and_cycle_waveform_0141(td):
    """v0.14.1: aim-bench scope + aim_scope MCP, DialogWindow theme checks, bipolar cycle waveform checks."""
    import numpy as np
    from PIL import Image, ImageDraw
    import bench as B
    import mcp_server as MS
    from look import ui_standards as US

    assert B.VERSION == "0.14.4" and MS.VERSION == "0.14.4"
    sdir = os.path.join(td, "v0141")
    os.makedirs(sdir, exist_ok=True)

    # 1. Generate synthetic kick + sidechain pulse & run aim-bench scope against builtin:gain:-3
    kick_wav = os.path.join(HERE, "signals", "ref-kick-lonlioni-04.wav")
    if not os.path.isfile(kick_wav):
        sr = 48000
        t = np.arange(sr // 2) / sr
        kick = (np.sin(2 * np.pi * (55 + 90 * np.exp(-t * 35)) * t) * np.exp(-t * 8.0)).astype(np.float32)
        kick_wav = os.path.join(sdir, "synth_kick.wav")
        B.write_wav(kick_wav, np.stack([kick, kick], 1), sr)
    sc_wav = os.path.join(sdir, "sidechain.wav")
    k_arr, k_sr = B.read_wav(kick_wav)
    sc = np.zeros_like(k_arr)
    n_sc = min(len(sc), int(0.05 * k_sr))
    t_sc = np.arange(n_sc) / k_sr
    pulse = 0.8 * np.sin(2 * np.pi * 120 * t_sc) * np.exp(-t_sc * 40)
    sc[:n_sc, 0] = pulse
    if sc.shape[1] > 1:
        sc[:n_sc, 1] = pulse
    B.write_wav(sc_wav, sc, k_sr)

    out_scope = os.path.join(sdir, "scope_out")
    pr = subprocess.run(
        [PY, BENCH, "scope", "--wav", kick_wav, "--ref", kick_wav, "--cand", "builtin:gain:-3", "--sidechain", sc_wav, "--zoom", "1/4", "--bpm", "120", "--out", out_scope],
        capture_output=True, text=True, timeout=60,
    )
    assert pr.returncode == 0, pr.stdout + pr.stderr
    sj = json.load(open(os.path.join(out_scope, "scope.json")))
    assert sj["bench"] == "0.14.4" and sj["check"] == "scope" and sj["pass"] is True and sj["sidechain"] is True, sj
    assert abs(sj["metrics"]["comparison"]["gr_peak_db"] - (-3.0)) < 0.6, sj["metrics"]["comparison"]
    assert sj["metrics"]["comparison"]["sub_phase_corr"] > 0.99, sj["metrics"]["comparison"]
    for fn in ("scope.json", "SCOPE.md", "scope-sheet.png", "scope.html"):
        assert os.path.isfile(os.path.join(out_scope, fn)), fn
    html = open(os.path.join(out_scope, "scope.html"), encoding="utf-8").read()
    assert "1/8" in html and "1 Bar" in html and "http://" not in html and "https://" not in html

    # 2. MCP tools/list (>= 12) + aim_scope call
    out_mcp = os.path.join(sdir, "scope_mcp")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aim_scope", "arguments": {"wav": kick_wav, "cand": "builtin:gain:-3", "out": out_mcp}}},
    ]
    pm = subprocess.run([PY, BENCH, "mcp"], input="\n".join(json.dumps(x) for x in reqs) + "\n", capture_output=True, text=True, timeout=60)
    assert pm.returncode == 0, pm.stderr
    by_id = {m["id"]: m for m in (json.loads(ln) for ln in pm.stdout.splitlines() if ln.strip()) if "id" in m}
    tools = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert len(tools) >= 12 and "aim_scope" in tools, tools
    assert by_id[3]["result"]["isError"] is False, by_id[3]
    inner = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert inner["data"]["bench"] == "0.14.4" and inner["data"]["check"] == "scope", inner

    # 3. ui-popups: DialogWindow source + screenshot tests (cool blue-slate chassis)
    bad_src = os.path.join(sdir, "dlg_bad")
    os.makedirs(bad_src, exist_ok=True)
    open(os.path.join(bad_src, "StreamsDialog.h"), "w").write(
        "void openStreams() {\n"
        "  juce::DialogWindow::LaunchOptions o;\n"
        "  o.dialogTitle = \"Stream from apps\";\n"
        "  o.useNativeTitleBar = true;\n"
        "  o.launchAsync();\n"
        "}\n"
    )
    r_bad = US.audit_ui_popups(os.path.join(sdir, "pop_bad"), source_dir=bad_src)
    kinds_bad = {i["kind"] for i in r_bad["issues"]}
    assert not r_bad["pass"] and "stock-juce-titlebar" in kinds_bad and "unthemed-dialog-window" in kinds_bad, r_bad

    good_src = os.path.join(sdir, "dlg_good")
    os.makedirs(good_src, exist_ok=True)
    open(os.path.join(good_src, "StreamsDialog.h"), "w").write(
        "void openStreams() {\n"
        "  juce::DialogWindow::LaunchOptions o;\n"
        "  o.dialogTitle = \"Stream from apps\";\n"
        "  o.useNativeTitleBar = false;\n"
        "  o.backgroundColour = juce::Colour(0xff1b212a);\n"
        "  if (auto* w = o.launchAsync()) w->setLookAndFeel(&customLnf);\n"
        "}\n"
    )
    r_good = US.audit_ui_popups(os.path.join(sdir, "pop_good"), source_dir=good_src)
    assert r_good["pass"] and r_good["errors"] == 0, r_good

    bad_png = os.path.join(sdir, "stream_bad.png")
    im = Image.new("RGB", (800, 500), (33, 40, 50))
    dr = ImageDraw.Draw(im)
    dr.rectangle([180, 40, 740, 430], fill=(16, 17, 21))
    dr.rectangle([180, 40, 740, 74], fill=(41, 50, 55))
    dr.rectangle([184, 44, 212, 70], fill=(141, 35, 35))
    im.save(bad_png)
    r_png_bad = US.audit_ui_popups(os.path.join(sdir, "pop_png_bad"), pictures=[bad_png])
    assert not r_png_bad["pass"] and any(i["kind"] == "stock-juce-dialog-screenshot" for i in r_png_bad["issues"]), r_png_bad

    clean_png = os.path.join(sdir, "stream_clean.png")
    im_c = Image.new("RGB", (800, 500), (33, 40, 50))
    dr_c = ImageDraw.Draw(im_c)
    dr_c.rectangle([180, 40, 740, 430], fill=(28, 34, 44))
    im_c.save(clean_png)
    r_png_ok = US.audit_ui_popups(os.path.join(sdir, "pop_png_ok"), pictures=[clean_png])
    assert r_png_ok["pass"] and r_png_ok["errors"] == 0, r_png_ok

    # 4. ui-waveform: symmetric ±abs blob + over-zoomed timebase vs clean bipolar cycle
    w_bad = os.path.join(sdir, "wf_bad")
    os.makedirs(w_bad, exist_ok=True)
    open(os.path.join(w_bad, "LiveWaveDeck.h"), "w").write(
        "static constexpr int kWaveCap = 16384;\n"
        "float windowSeconds = 6.0f;\n"
        "void paintWave(juce::Graphics& g) {\n"
        "  juce::Path wavePath;\n"
        "  float y = midY - std::abs(sample) * halfH;\n"
        "  wavePath.cubicTo(0, y, 1, y, 2, y);\n"
        "}\n"
    )
    rw_bad = US.audit_ui_waveform(os.path.join(sdir, "wf_bad_out"), source_dir=w_bad)
    wk_bad = {i["kind"] for i in rw_bad["issues"]}
    assert "symmetric-abs-blob-waveform" in wk_bad and "overzoomed-blob-timebase" in wk_bad, rw_bad

    w_good = os.path.join(sdir, "wf_good")
    os.makedirs(w_good, exist_ok=True)
    open(os.path.join(w_good, "Oscilloscope.h"), "w").write(
        "static constexpr int kWaveCap = 131072;\n"
        "const char* timebase = \"1 Bar 1/2 1/4 1/8\";\n"
        "const char* trigger = \"Sync Audio\";\n"
        "void paintWave(juce::Graphics& g) {\n"
        "  juce::Path wavePath;\n"
        "  float y = midY - sample * halfH;\n"
        "  wavePath.cubicTo(0, y, 1, y, 2, y);\n"
        "}\n"
    )
    rw_good = US.audit_ui_waveform(os.path.join(sdir, "wf_good_out"), source_dir=w_good)
    assert rw_good["pass"] and rw_good["errors"] == 0 and rw_good["warnings"] == 0, rw_good

    print("PASS: v0.14.1 scope + aim_scope MCP + DialogWindow theme + bipolar cycle waveform")


def test_bounce_match_and_materials_0142(td):
    """v0.14.2: 5-point real-audio bounce-match sweep, 5 materials (transient vs tonal), self-null guard & MCP #13."""
    import bench as B
    import mcp_server as MS
    import bounce_match as BM

    assert B.VERSION == "0.14.4" and MS.VERSION == "0.14.4" and BM.VERSION == "0.14.4"
    bdir = os.path.join(td, "v0142")
    os.makedirs(bdir, exist_ok=True)

    # 1. Generate 5-material transient vs tonal pack (kick, snare, hihat, bass, vocal)
    mat_dir = os.path.join(bdir, "materials")
    pm = subprocess.run([PY, BENCH, "bounce-match", "materials", "--out", mat_dir, "--rate", "48000"], capture_output=True, text=True, timeout=60)
    assert pm.returncode == 0, pm.stdout + pm.stderr
    mj = json.load(open(os.path.join(mat_dir, "materials.json")))
    assert mj["bench"] == "0.14.4" and set(mj["materials"].keys()) == {"kick", "snare", "hihat", "bass", "vocal"}, mj
    assert mj["materials"]["kick"]["group"] == "transient" and mj["materials"]["snare"]["group"] == "transient" and mj["materials"]["hihat"]["group"] == "transient"
    assert mj["materials"]["bass"]["group"] == "tonal" and mj["materials"]["vocal"]["group"] == "tonal"
    for mn in ("kick", "snare", "hihat", "bass", "vocal"):
        assert os.path.isfile(os.path.join(mat_dir, f"{mn}.wav")), mn

    # 2. Capture 5-point (0/25/50/75/100%) x 2-level (-18/-3 dBFS) x 5-material Reference Pack (50 bounces)
    pack_dir = os.path.join(bdir, "pack_gain")
    pc = subprocess.run(
        [PY, BENCH, "bounce-match", "capture", "--ref", "builtin:gain", "--param", "Gain", "--points", "0,25,50,75,100", "--levels", "-18,-3", "--out", pack_dir],
        capture_output=True, text=True, timeout=120,
    )
    assert pc.returncode == 0, pc.stdout + pc.stderr
    man = json.load(open(os.path.join(pack_dir, "manifest.json")))
    assert man["bench"] == "0.14.4" and len(man["entries"]) == 50 and man["deterministic"] is True, man
    assert man["self_null_db"] <= -90.0 and len(man["points"]) == 5, man
    assert os.path.isfile(os.path.join(pack_dir, "PACK.md"))

    # 3. Compare identical candidate -> PASS with artifacts (sheet + scope + offline A/B player)
    cmp_ok = os.path.join(bdir, "cmp_ok")
    po = subprocess.run(
        [PY, BENCH, "bounce-match", "compare", "--pack", pack_dir, "--cand", "builtin:gain", "--out", cmp_ok],
        capture_output=True, text=True, timeout=120,
    )
    assert po.returncode == 0, po.stdout + po.stderr
    ro = json.load(open(os.path.join(cmp_ok, "bounce-match.json")))
    assert ro["bench"] == "0.14.4" and ro["pass"] is True and ro["errors"] == 0, ro
    assert ro["transient_vs_tonal"]["transient"]["count"] == 30 and ro["transient_vs_tonal"]["tonal"]["count"] == 20, ro["transient_vs_tonal"]
    assert ro["worst_cell"]["null_db"] <= -90.0, ro["worst_cell"]
    for fp in (
        os.path.join(cmp_ok, "bounce-match.json"),
        os.path.join(cmp_ok, "BOUNCE-MATCH.md"),
        os.path.join(cmp_ok, "bounce-match-sheet.png"),
        os.path.join(cmp_ok, "worst-scope", "scope.html"),
        os.path.join(cmp_ok, "ab_player.html"),
    ):
        assert os.path.isfile(fp), fp
    ab_html = open(os.path.join(cmp_ok, "ab_player.html"), encoding="utf-8").read()
    assert "http://" not in ab_html and "https://" not in ab_html

    # 4. Compare nonlinear divergent candidate (tanh) -> FAIL cleanly
    cmp_bad = os.path.join(bdir, "cmp_bad")
    pb = subprocess.run(
        [PY, BENCH, "bounce-match", "compare", "--pack", pack_dir, "--cand", "builtin:tanh:2.5", "--out", cmp_bad, "--no-ab", "--no-scope"],
        capture_output=True, text=True, timeout=120,
    )
    assert pb.returncode == 1, pb.stdout + pb.stderr
    rb = json.load(open(os.path.join(cmp_bad, "bounce-match.json")))
    assert rb["pass"] is False and rb["errors"] > 0, rb

    # 5. Non-determinism guard: noisy reference is flagged deterministic=False
    pack_nz = os.path.join(bdir, "pack_noise")
    pn = subprocess.run(
        [PY, BENCH, "bounce-match", "capture", "--ref", "builtin:noise:-40", "--param", "Mix", "--points", "0,50,100", "--levels", "-3", "--materials", "kick", "--out", pack_nz],
        capture_output=True, text=True, timeout=60,
    )
    assert pn.returncode == 0, pn.stdout + pn.stderr
    mnz = json.load(open(os.path.join(pack_nz, "manifest.json")))
    assert mnz["deterministic"] is False and mnz["self_null_db"] > -90.0, mnz

    # 6. MCP tool #13 aim_bounce_match
    out_mcp = os.path.join(bdir, "mcp_mats")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aim_bounce_match", "arguments": {"mode": "materials", "out": out_mcp}}},
    ]
    pmcp = subprocess.run([PY, BENCH, "mcp"], input="\n".join(json.dumps(x) for x in reqs) + "\n", capture_output=True, text=True, timeout=60)
    assert pmcp.returncode == 0, pmcp.stderr
    by_id = {m["id"]: m for m in (json.loads(ln) for ln in pmcp.stdout.splitlines() if ln.strip()) if "id" in m}
    tools = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert len(tools) >= 13 and "aim_bounce_match" in tools, tools
    assert by_id[3]["result"]["isError"] is False, by_id[3]
    inner = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert inner["data"]["bench"] == "0.14.4" and len(inner["data"]["materials"]) == 5, inner
    print("PASS: v0.14.2 bounce-match (5-stop pack, 5 transient/tonal materials, self-null guard, scope+AB, MCP #13)")


def test_proq_eq_curve_weight_0143(td):
    """v0.14.3: Pro-Q EQ line-weight standard (source + screenshot + emulation_curve_override)."""
    import numpy as np
    from PIL import Image, ImageDraw
    import bench as B
    import mcp_server as MS
    from look import ui_standards as US

    assert B.VERSION == "0.14.4" and MS.VERSION == "0.14.4"
    qdir = os.path.join(td, "v0143")
    os.makedirs(qdir, exist_ok=True)

    bad_src = os.path.join(qdir, "eq_bad")
    os.makedirs(bad_src, exist_ok=True)
    open(os.path.join(bad_src, "EqGraph.h"), "w").write(
        "void paint(juce::Graphics& g) {\n"
        "  const char* modes = \"HighPass LowPass HighCut LowCut\";\n"
        "  float y0 = gainToY(0.0f); juce::ignoreUnused(modes, y0);\n"
        "  g.reduceClipRegion(plotRect);\n"
        "  juce::Path totalCurve, bandCurve;\n"
        "  g.strokePath(totalCurve, juce::PathStrokeType(3.8f, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));\n"
        "  g.strokePath(bandCurve, juce::PathStrokeType(2.8f, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));\n"
        "}\n"
        "void mouseDoubleClick(const juce::MouseEvent&) { removeBand(); }\n"
        "void mouseDrag(const juce::MouseEvent&) { if (isHighPass) setQ(1.0f); }\n"
    )
    rb = US.audit_eq_filter_behavior(os.path.join(qdir, "out_bad"), source_dir=bad_src)
    bk = {i["kind"] for i in rb["issues"]}
    assert not rb["pass"] and "eq-curve-too-thick" in bk and "eq-band-curve-too-thick" in bk, rb

    ro = US.audit_eq_filter_behavior(os.path.join(qdir, "out_ovr"), source_dir=bad_src, emulation_curve_override=True)
    assert ro["pass"] and ro["emulation_curve_override"] is True, ro

    good_src = os.path.join(qdir, "eq_good")
    os.makedirs(good_src, exist_ok=True)
    open(os.path.join(good_src, "EqGraph.h"), "w").write(
        "void paint(juce::Graphics& g) {\n"
        "  const char* modes = \"HighPass LowPass HighCut LowCut\";\n"
        "  float y0 = gainToY(0.0f); juce::ignoreUnused(modes, y0);\n"
        "  g.reduceClipRegion(plotRect);\n"
        "  juce::Path totalCurve, bandCurve;\n"
        "  g.strokePath(totalCurve, juce::PathStrokeType(1.8f, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));\n"
        "  g.strokePath(bandCurve, juce::PathStrokeType(1.2f, juce::PathStrokeType::curved, juce::PathStrokeType::rounded));\n"
        "}\n"
        "void mouseDoubleClick(const juce::MouseEvent&) { removeBand(); }\n"
        "void mouseDrag(const juce::MouseEvent&) { if (isHighPass) setQ(1.0f); }\n"
    )
    rg = US.audit_eq_filter_behavior(os.path.join(qdir, "out_good"), source_dir=good_src)
    assert rg["pass"] and rg["errors"] == 0 and rg["warnings"] == 0, rg

    pts = [(x, 350 - 90 * np.exp(-((x - 600) / 110.0) ** 2) + 60 * np.exp(-((x - 350) / 80.0) ** 2)) for x in range(40, 1160, 4)]
    im_bad = Image.new("RGB", (1200, 700), (14, 17, 22))
    ImageDraw.Draw(im_bad).line(pts, fill=(80, 240, 165), width=5)
    p_bad = os.path.join(qdir, "eq_thick.png")
    im_bad.save(p_bad)
    rpb = US.audit_eq_filter_behavior(os.path.join(qdir, "out_pbad"), pictures=[p_bad])
    assert not rpb["pass"] and any(i["kind"] == "eq-curve-too-thick-visual" for i in rpb["issues"]), rpb

    im_ok = Image.new("RGB", (1200, 700), (14, 17, 22))
    ImageDraw.Draw(im_ok).line(pts, fill=(235, 200, 90), width=2)
    p_ok = os.path.join(qdir, "eq_proq.png")
    im_ok.save(p_ok)
    rpo = US.audit_eq_filter_behavior(os.path.join(qdir, "out_pok"), pictures=[p_ok])
    assert rpo["pass"] and rpo["errors"] == 0, rpo
    print("PASS: v0.14.3 Pro-Q EQ curve weight (source, visual, emulation_curve_override)")


def test_four_part_help_standard_0144(td):
    """v0.14.4: 4-Part Help System inside Gear -> Help (warn in dev, error with --release)."""
    import bench as B
    import mcp_server as MS
    from look import ui_standards as US

    assert B.VERSION == "0.14.4" and MS.VERSION == "0.14.4"
    hdir = os.path.join(td, "v0144")
    os.makedirs(hdir, exist_ok=True)

    # 1. Legacy plugin: Gear + Version + Hover Help + 50% size only (missing #2, #3, #4)
    legacy_src = os.path.join(hdir, "legacy")
    os.makedirs(legacy_src, exist_ok=True)
    open(os.path.join(legacy_src, "Editor.h"), "w").write(
        "juce::TooltipWindow tooltipWindow{this};\n"
        "void openGearMenu() { addItem(JucePlugin_VersionString); addItem(\"50%\"); knob.setTooltip(\"Drive\"); }\n"
    )
    r_dev = US.audit_ui_chrome_standard(os.path.join(hdir, "out_dev"), source_dir=legacy_src, release=False)
    wk = {i["kind"] for i in r_dev["issues"]}
    assert r_dev["pass"] is True and r_dev["errors"] == 0 and r_dev["warnings"] == 3, r_dev
    assert wk == {"chrome-missing-section-hints", "chrome-missing-interactive-tour", "chrome-missing-searchable-manual"}, wk

    r_rel = US.audit_ui_chrome_standard(os.path.join(hdir, "out_rel"), source_dir=legacy_src, release=True)
    assert r_rel["pass"] is False and r_rel["errors"] == 3 and r_rel["warnings"] == 0, r_rel

    # 2. Full 4-Part Help plugin -> PASS 0 err, 0 warn even with release=True
    full_src = os.path.join(hdir, "full")
    os.makedirs(full_src, exist_ok=True)
    open(os.path.join(full_src, "Editor.h"), "w").write(
        "juce::TooltipWindow tooltipWindow{this};\n"
        "bool sectionHints = false;\n"
        "void openGearMenu() {\n"
        "  addItem(JucePlugin_VersionString); addItem(\"50%\"); knob.setTooltip(\"Drive\");\n"
        "  addItem(\"Section Hints\"); addItem(\"Guided Tour\"); addItem(\"Manual\");\n"
        "}\n"
        "void buildTour() { addButton(\"Back\"); addButton(\"Next\"); addButton(\"Skip\"); addButton(\"Done\"); }\n"
        "void openManual() { juce::TextEditor searchBox; ManualOverlay m; }\n"
    )
    r_full = US.audit_ui_chrome_standard(os.path.join(hdir, "out_full"), source_dir=full_src, release=True)
    assert r_full["pass"] is True and r_full["errors"] == 0 and r_full["warnings"] == 0, r_full
    assert all(r_full["help_tiers"].values()), r_full["help_tiers"]
    print("PASS: v0.14.4 4-Part Help Standard (warn in dev, error with --release, full pass)")


def main():
    with tempfile.TemporaryDirectory() as td:
        test_doctor_builtins(td)
        test_limiter_stress_and_gate_new(td)
        test_preset_save_ux_standard(td)
        test_ui_value_formatting(td)
        test_ui_section_consistency(td)
        test_thdn_no_duplicate_and_paired_compare(td)
        test_eq_visual_button_false_positive_fix(td)
        test_ui_text_alignment(td)
        test_ui_control_readouts(td)
        test_ref_parity(td)
        test_ui_spectrum_boxcar_and_option_a(td)
        test_aliasing_check_and_gate(td)
        test_ab_player_standard(td)
        test_mcp_and_perceptual(td)
        test_perceptual_warp_and_joins(td)
        test_scrolling_scope_and_bass_control_audit(td)
        test_zword_decode_and_mcp(td)
        test_scope_dialog_and_cycle_waveform_0141(td)
        test_bounce_match_and_materials_0142(td)
        test_proq_eq_curve_weight_0143(td)
        test_four_part_help_standard_0144(td)
    print("ALL PASS")


if __name__ == "__main__":
    main()
