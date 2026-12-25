# AIM Benchmark

AIM Benchmark (`v0.14.3`) is an audio plug-in QA toolkit for developers and AI-assisted build workflows. It runs repeatable audio and interface checks and writes reports that people, build scripts, and coding agents can review. See [CHANGELOG.md](CHANGELOG.md) and [Releases](../../releases) for version history and fixes.

- **Audio baseline (`doctor`)** checks opening gain, frequency response, harmonics, noise, and DC offset.
- **5-point real-audio bounce-match sweep (`bounce-match` / `aim_bounce_match`)** bounces a reference plug-in once across **`0%, 25%, 50%, 75%, 100%`**, **`-18, -3 dBFS`**, and **5 materials grouped Transient vs. Tonal** (`kick`, `snare`, `hihat` vs. `bass`, `vocal` — auto-uses `signals/material/<name>.wav` or `--material`, with deterministic offline synthetic fallbacks). Freezes a reusable Reference Pack (`manifest.json` with display text & latency per stop), checks **self-determinism** (`self_null_db`), flags **knob taper mismatch**, and outputs `bounce-match.json`, `BOUNCE-MATCH.md`, `bounce-match-sheet.png`, worst-stop `worst-scope/scope.html`, and offline `ab_player.html`.
- **Real-audio & sidechain oscilloscope (`scope` / `aim_scope`)** renders a trigger-locked bipolar oscilloscope sheet (`scope-sheet.png`), metrics (`scope.json` / `SCOPE.md`: lag, null dB, GR peak, crest delta, attack/decay ms, sub 20–120 Hz energy & phase correlation, DC, clip count), and a 100% offline interactive HTML scope (`scope.html` with `1/8`, `1/4`, `1/2`, `1 Bar`, `Full` zoom & Web Audio preview).
- **Zero-dependency MCP server (`aim-bench mcp`)** exposes 13 typed stdio JSON-RPC tools (`aim_doctor`, `aim_aliasing`, `aim_perceptual`, `aim_ab_player`, `aim_run`, `aim_study`, `aim_gate_new`, `aim_gate_run`, `aim_gate_verify`, `aim_ui_audit`, `aim_decode`, `aim_scope`, `aim_bounce_match`) for Claude Code, Codex, Antigravity, and local agents.
- **Fast binary decode & decompile (`decode` / `aim_decode`)** wraps [`sai2fast/zword`](https://github.com/sai2fast/zword) (Apache-2.0, installed separately from its releases) for quick whole-binary inspection, symbol/string search, caller lookup, and clean C pseudocode (`decode.json` + `DECODE.md`, plus `--raw` passthrough). Agent convention: announce **"We're going to decode this"** whenever running Zword through AIM Benchmark.
- **Perceptual 24-Bark audibility, warp tracking & edit-join detector (`perceptual`)** supports `--mode fixed` (loudest active-window NCC + 16-tap windowed-sinc fractional shift), `--mode warp` (windowed lag tracking for time-varying vocals), and `--mode joins --cuts` (time-shift-invariant click, crossfade phase-dip, and timbre-jump detection).
- **Anti-aliasing & oversampling audit (`aliasing` + `audio-aliasing` gate)** measures high-frequency folded aliasing (`5 kHz`, `10 kHz`, `19+20 kHz` CCIF), flags nonlinear DSP without oversampling + `ALIAS SHIFT`, requires oversampling to default `OFF` (zero added delay), and verifies latency parity.
- **Limiter stress (`limiter-stress`)** compares distortion, intermodulation, and true-peak overshoot at stepped input levels.
- **VST3 measurement (`run`)** hosts plug-ins offline and compares the same test signals across a candidate and reference (with deterministic `thdn_levels` and occurrence-paired comparison).
- **Number formatting (`ui-value-formatting` + `blocks/DaneNumbers.h`)** enforces ~3 significant digits, real units (`Hz`/`kHz`, `+dB`/`-dB`, `ms`/`s`, `LUFS`, `%`, `:1`), no `-0.0`, and automatic protection for musical note-division scales (`1/64`…`1`).
- **Interface, spectrum, scrolling scope, dialog theme, Pro-Q EQ line-weight & alignment reviews (`layout`, `ui-popups`, `ui-text`, `ui-text-alignment`, `ui-control-readouts`, `ref-parity`, `ui-spectrum`, `ui-waveform`, `ui-section-consistency`, `eq-filter-behavior`, `ui-presets-standard`)** check layout manifests, themed child `DialogWindow` chrome (no stock JUCE slate titlebar/red close button even on cool blue-slate chassis), pill/button text centering, smooth Option A Gaussian (`sigma = 0.085` oct) FFT analyzers, true signed bipolar waveform cycles (no mirrored `±abs` blobs or over-zoomed multi-second windows), smooth time-domain scrolling oscilloscopes (`>= 25 ms` smoothed/peak-held envelope, cubic curves, filled ribbon paths), section consistency, **Pro-Q EQ curve line thickness (`1.75–2.0 px` composite, `1.0–1.5 px` band hairlines, explicit `--emulation-curve-override` only for device emulations)**, Low/High Cut curve behavior, and in-plug-in Preset Save dialogs.
- **Reports & Standardized A/B Match Listener (`ab-player`, `report-html`)** generate structured JSON, Markdown, plots, and 100% offline Web Audio comparison players (`1`–`9` 12 ms crossfade keys, drag-to-loop waveform canvas, quick loop presets, and live 5-band Spectral + Transient-vs-Sustain `T–S` tables).

## Quick checks

Run UI, number-formatting, alignment, or source audits on a JUCE plug-in project:

```powershell
.\aim-bench.cmd ui-presets-standard --source "C:\Path\To\PluginSource" --require-folder-picker --out .\reports\presets
.\aim-bench.cmd ui-value-formatting --source "C:\Path\To\PluginSource" --bundle "C:\Path\To\MyPlugin.vst3" --out .\reports\numbers
.\aim-bench.cmd ui-text-alignment --source "C:\Path\To\PluginSource" --pictures ".\snaps\*.png" --out .\reports\alignment
.\aim-bench.cmd ui-control-readouts --source "C:\Path\To\PluginSource" --pictures ".\snaps\*.png" --out .\reports\readouts
.\aim-bench.cmd ref-parity --ref-pictures ".\ref\active.png" --our-pictures ".\snaps\active.png" --inventory ".\ref-inventory.json" --out .\reports\ref-parity
.\aim-bench.cmd ab-player --title "Match Listener" --badge "PROD" --track "Ref=.\ref.wav" --track "Before=.\before.wav" --track "After V1=.\v1.wav" --out .\reports\ab_player.html --write-metrics
```

You can drop [`app/blocks/DaneNumbers.h`](app/blocks/DaneNumbers.h) (`dane::TidyFloat`) straight into JUCE parameter definitions to satisfy the DAW/UI number rules without changing parameter IDs, ranges, or sound.

## Windows x64 preview

Download the Windows x64 ZIP from [Releases](../../releases), extract the entire ZIP, then open PowerShell in the extracted folder. Python and the measurement dependencies are included.

```powershell
.\aim-bench.cmd doctor builtin:identity --out .\reports\baseline
.\aim-bench.cmd doctor "C:\Path\To\MyPlugin.vst3" --out .\reports\plugin
.\aim-bench.cmd limiter-stress --cand "Identity|builtin:identity" --cand "Tanh|builtin:tanh:2.0" --out .\reports\limiter
.\aim-bench.cmd layout --layout "C:\Path\To\layout.json" --out .\reports\layout
```

Read the Markdown report first. JSON is available for automation. A reported failure can be a measurement or layout result. Check the report before retrying.

## Platform support

The cross-platform suite covers offline VST3 hosting, `doctor`, `limiter-stress`, `layout`, source/parameter/UI audits, and Python regression checks (`tests_012.py`). Apple Audio Units, `ImgTool` Vision OCR, and `BusCapture` hardware loopback require macOS. For comparisons using music, pass your own WAV with `--music`.

## Building the native host

From the `app` directory, use CMake and the Visual Studio C++ toolchain (or Xcode/Ninja on macOS) with a JUCE 8 checkout:

```powershell
cmake -S host -B build -A x64 "-DJUCE_DIR=C:\Path\To\JUCE"
cmake --build build --config Release
cmake --install build --config Release --prefix .
```

## License

AIM Benchmark is released under AGPL-3.0. See [LICENSE](LICENSE) and [JUCE-LICENSE.md](JUCE-LICENSE.md) for details.
