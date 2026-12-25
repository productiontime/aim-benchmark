# Changelog

All notable releases of **AIM Benchmark** are documented here and published under [GitHub Releases](../../releases).

## [v0.14.4] — 2026-12-25

### Added
- **4-Part Help Standard (`app/look/ui_standards.py` `ui-chrome-standard`)**
  - Tracks all four help tiers inside `Gear → Help`:
    1. **Hover Help** toggle (`TooltipWindow` + `setTooltip`) — always required (`error`).
    2. **Section Hints** toggle (`chrome-missing-section-hints`) — brief inline descriptions next to sections/labels, starting OFF to keep the UI clean.
    3. **Interactive Guided Tour** (`chrome-missing-interactive-tour`) — section-by-section spotlight walkthrough with **Back / Next / Skip / Done**.
    4. **In-Plugin Searchable Manual** (`chrome-missing-searchable-manual`) — themed overlay screen inside the plug-in with a clickable section list + live search bar (optional PDF export later).
  - Parts #2–#4 emit **warnings** during normal/dev builds and become **hard errors** when `--release` is passed.
  - Bumps `VERSION` to `0.14.4` across `app/bench.py`, `app/mcp_server.py`, `app/perceptual.py`, `app/scope.py`, `app/bounce_match.py`, and `app/deep/zword_decode.py`.
  - Adds `test_four_part_help_standard_0144` in `app/tests_012.py`.

## [v0.14.3] — 2026-12-25

### Added
- **Pro-Q EQ Line-Weight & Visual Discipline Standard (`app/look/ui_standards.py` `eq-filter-behavior`)**
  - Locks **Pro-Q crisp line thickness** as the default standard for EQ displays:
    - Main/composite EQ curve: **`1.75–2.0 px`** logical width (`<= 2.5 px` max; flags **`eq-curve-too-thick`** error on `strokePath` > `2.5f`).
    - Individual band curves: **`1.0–1.5 px`** hairline (`<= 2.0 px`; flags **`eq-band-curve-too-thick`** warn).
    - Screenshot thickness audit: flags bloated/neon EQ curves (`>= 2.30 px` normalized logical median width; **`eq-curve-too-thick-visual`** error) while passing crisp `1.0–2.0 px` Pro-Q curves.
  - Adds **`--emulation-curve-override`** / `"emulation_curve_override": true` for explicit device emulations whose curves intentionally differ.
  - Bumps `VERSION` to `0.14.3` across `app/bench.py`, `app/mcp_server.py`, `app/perceptual.py`, `app/scope.py`, `app/bounce_match.py`, and `app/deep/zword_decode.py`.
  - Adds `test_proq_eq_curve_weight_0143` in `app/tests_012.py`.

## [v0.14.2] — 2026-12-25

### Added
- **5-Point Real-Audio Reference Bounce Pack & Transient/Tonal Bit-Match Sweep (`aim-bench bounce-match` / `app/bounce_match.py`)**
  - Adds `materials`, `capture`, and `compare` subcommands across **5 parameter stops (`0%, 25%, 50%, 75%, 100%`)**, **2 input levels (`-18, -3 dBFS`)**, and **5 materials grouped Transient vs. Tonal**: `kick`, `snare`, `hihat` (`1-bar` 120 BPM groove) vs. `bass`, `vocal` (auto-loads `signals/material/<name>.wav` or `--material name=/path.wav`; ships deterministic offline synthetic builders with zero copyrighted samples).
  - Freezes a reusable Reference Pack (`dry/`, `ref/`, `manifest.json` with parameter display text & reported latency per stop, `PACK.md`) with a **self-determinism double-bounce guard** (`self_null_db` / `deterministic`) so noisy/modulated references don't trigger impossible null targets.
  - Compares aligned `null_db`, level delta, crest delta, 24-Bark perceptual score, display-text parity, and **knob taper mismatch** (`taper_mismatch`), writing `bounce-match.json`, `BOUNCE-MATCH.md`, `bounce-match-sheet.png`, worst-stop `worst-scope/scope.html`, and offline `ab_player.html`.
- **`aim_bounce_match` MCP Tool (#13) & Version Parity**
  - Exposes `aim_bounce_match` (`materials` / `capture` / `compare`) in `app/mcp_server.py` (now 13 typed tools).
  - Bumps `VERSION` to `0.14.2` across `app/bench.py`, `app/mcp_server.py`, `app/perceptual.py`, `app/scope.py`, `app/deep/zword_decode.py`, and `app/bounce_match.py`.

## [v0.14.1] — 2026-12-24

### Added
- **Real-Audio & Sidechain Trigger-Locked Oscilloscope (`aim-bench scope` / `app/scope.py`)**
  - Renders trigger-locked bipolar waveform overlays (`dry`, `ref`, `cand`, optional `sidechain`) plus an envelope delta / GR trace to **`scope-sheet.png`**, **`scope.json`**, **`SCOPE.md`**, and a 100% offline **`scope.html`** viewer (`1/8`, `1/4`, `1/2`, `1 Bar`, `Full` zoom, trace toggles, hover readout, and Web Audio preview).
  - Measures aligned lag (`smp` / `ms`), null dB, GR peak, crest delta, attack/decay ms, sub (20–120 Hz) energy & phase correlation, DC offset, and clip sample count.
  - Exposes **`aim_scope`** as MCP tool #12 in `app/mcp_server.py`.
- **Child `DialogWindow` Theme Guardrails (`app/look/ui_standards.py` `ui-popups`)**
  - Detects unthemed child `DialogWindow` / `DocumentWindow` / `AlertWindow` / `CallOutBox` launches (**`unthemed-dialog-window`**), native OS titlebars (**`stock-juce-titlebar`**), and stock JUCE slate-teal titlebar + red close button chrome in screenshots (**`stock-juce-dialog-screenshot`**, without bailing out on cool blue-slate chassis) plus stark titlebar/interior clashes (**`dialog-theme-clash-screenshot`**).
- **Bipolar Cycle Waveform Standards (`app/look/ui_standards.py` `ui-waveform`)**
  - Enforces the bipolar cycle waveform standard and flags mirrored `±abs(sample)` blob plots (**`symmetric-abs-blob-waveform`**) and hardcoded `>= 4 s` windows lacking zoom controls (**`overzoomed-blob-timebase`**), while skipping scrolling level/GR meters.
  - Bumps `VERSION` to `0.14.1` across `app/bench.py`, `app/mcp_server.py`, `app/perceptual.py`, `app/deep/zword_decode.py`, and `app/scope.py`.

## [v0.14.0] — 2026-12-22

### Added
- **Zword Fast Rust Binary Decoder (`aim-bench decode` / `app/deep/zword_decode.py`)**
  - Integrates [`sai2fast/zword`](https://github.com/sai2fast/zword) (`v0.2.4`, Apache-2.0) for fast whole-binary inspection, symbol/string search, Mach-O entropy check, caller lookup, and clean byte-backed C pseudocode generation (`decode.json` + `DECODE.md`, plus `--raw` passthrough to `zword`).
  - Enforces private `0700` store permissions required by Zword's macOS path trust check and surfaces JSON error messages cleanly.
- **`aim_decode` MCP Tool (#11) & Verbal Signal Convention**
  - Adds `aim_decode` to `app/mcp_server.py` (now 11 typed tools, with automatic offline fallback).
  - Establishes the agent verbal signal convention: announce **"We're going to decode this"** whenever running AIM Benchmark's Zword engine so users know which decoder is active.
  - Bumps `VERSION` to `0.14.0` across `app/bench.py`, `app/mcp_server.py`, `app/perceptual.py`, and `app/deep/zword_decode.py`.

## [v0.13.2] — 2026-12-19

### Added
- **Time-Domain Scrolling Scope Audit (`app/look/ui_standards.py`, wired into `ui-spectrum` & `ui-waveform`)**
  - Closes the blind spot where non-FFT scrolling level/GR/bass-control oscilloscopes (e.g. `LOW-END OSCILLOSCOPE` / `ScopeView`) slipped past FFT-only `ui-spectrum` audits.
  - Flags **`scope-subbass-aliasing`** (`<= 15 ms` raw peak sampling hop without a `>= 25 ms` peak-held or smoothed envelope, which aliases `35–45 Hz` sub-bass half-cycles into choppy spikes), **`jagged-scope-curve`** (unsmoothed `lineTo()` loops lacking cubic/Catmull-Rom/quadratic curves), and **`blocky-scope-bars`** (stacked vertical `addRectangle()`/`fillRect()` bars instead of smooth filled ribbon paths).
  - Adds **`blocky-scope-screenshot`** detection to `ui-waveform --pictures` (`max_chroma=140` so colored gold/coral stacked bars are caught alongside grey cliffs).
- **Universal `ui-waveform` Gate Coverage (`app/gate/gate.py`)**
  - Moves `ui-waveform` into the unconditional base requirements of `aim-bench gate new` across all profiles (`general`, `eq`, and `compressor`).
  - Bumps `VERSION` to `0.13.2` across `app/bench.py`, `app/mcp_server.py`, and `app/perceptual.py`.

## [v0.13.1] — 2026-12-18

### Fixed & Added
- **Perceptual Warp Mode (`aim-bench perceptual --mode warp`)**
  - Tracks time-varying vocal alignment window-by-window (`200 ms` window, `100 ms` hop, local Normalized Cross-Correlation `±150 ms` default via `--max-lag-ms`) so intentional timing slides no longer look like giant errors.
- **Edit-Join Click / Dip / Timbre-Jump Detector (`aim-bench perceptual --mode joins --cuts <file|csv>`)**
  - Time-shift-invariant artifact detector at cut points (`JSON`/`CSV`/`TXT` or comma-separated seconds) scoring waveform slope discontinuity clicks, Bark-masked `>3 kHz` bursts (with HF noise-floor clamping and `0.0 dB` Bark audibility gating), crossfade phase-cancellation dips, and abrupt formant/timbre jumps.
- **Upgraded Alignment (`--mode fixed`) & Version Parity**
  - Selects the loudest active 4-second window (fixing leading-silence alignment failures), uses silence-guarded true Normalized Cross-Correlation (`±250 ms`, eliminating overlap-length bias on short 25–80 ms snippets), and applies 16-tap Hann-windowed sinc fractional shift.
  - Bumps `VERSION` consistently to `0.13.1` across `app/bench.py`, `app/mcp_server.py`, and `app/perceptual.py`, and updates the `aim_perceptual` MCP tool schema (`mode`, `cuts`, `max_lag_ms`, optional `ref` in `joins` mode).

## [v0.13.0] — 2026-12-18

### Added
- **Zero-Dependency Stdio MCP Server (`aim-bench mcp` / `app/mcp_server.py`)**
  - Exposes 10 typed JSON-RPC 2.0 MCP tools over stdio (`aim_doctor`, `aim_aliasing`, `aim_perceptual`, `aim_ab_player`, `aim_run`, `aim_study`, `aim_gate_new`, `aim_gate_run`, `aim_gate_verify`, `aim_ui_audit`) using pure Python stdlib (supports both newline-delimited JSON-RPC and `Content-Length` framing).
- **Native 24-Bark-Band Perceptual Audibility & Masking Audit (`aim-bench perceptual` / `app/perceptual.py`)**
  - Auto time/gain aligns reference and candidate renders (`±2048` sample FFT cross-correlation with parabolic sub-sample lag), runs 24 Zwicker critical bands with simultaneous masking spreading (`nmr_db`, `delta_db`, `lsd_db`, `mod_diff_db`), reports a `0–100` perceptual score, estimated ODG (`0.0..-4.0`), and `phase_only_alert`, writing `perceptual.json`, `PERCEPTUAL.md`, and `perceptual-sheet.png`.

## [v0.12.6] — 2026-12-18

### Added
- **Standardized Interactive A/B Match Player (`aim-bench ab-player` & upgraded `report-html`)**
  - Introduces a 100% offline, self-contained HTML listener (`app/ab_player.py`, zero external CDN links) across all A/B, before/after, and candidate comparisons: synchronized multi-track Web Audio playback with `12 ms` linear crossfades (`1`–`9` hotkeys), high-DPI drag-to-loop waveform canvas, quick loop presets, and live-updating 5-band Spectral + Transient-vs-Sustain (`T–S`) gap tables.
  - Supports level-matched WAV comparison out of the box, precomputed `--metrics ab_metrics.json` passthrough, and automatic `--dir <run-dir>` embedding inside `aim-bench report-html`.

## [v0.12.5] — 2026-12-18

### Added
- **Anti-Aliasing & Oversampling + ALIAS SHIFT Audit (`aim-bench aliasing` & `audio-aliasing` gate)**
  - Measures folded aliasing on `5003 Hz`, `10007 Hz`, and `19+20 kHz` CCIF test signals via 4-term Blackman-Harris FFT (`aliasing.json`, `ALIASING.md`, `aliasing-sheet.png`).
  - Checks source code and plugin parameters so nonlinear DSP/aliasing stages expose Oversampling + `ALIAS SHIFT` (`OFF` by default for zero latency, paired latency parity between ON and OFF, and measurable aliasing drop).
  - Wires `audio-aliasing` automatically into `aim-bench gate new` across `general`, `compressor`, and `eq` profiles.

## [v0.12.4] — 2026-12-18

### Added & Fixed
- **Option A Smooth Musical Gaussian Spectrum Standard (`ui-spectrum` & `gate new --profile general|compressor|eq`)**
  - Rejects unweighted `[lo, hi]` boxcar bin-averaging loops across FFT helpers (`boxcar-bin-averaging`) and prescribes log-frequency Gaussian weighting (`sigma = 0.085` octaves) with continuous spline rendering (`app/signals/visual-refs/spectrum-option-a-gaussian.png`).
  - Upgrades screenshot stair-step plateau detection (`_detect_skyscraper_blocks`) to catch faint tinted flat-top skyscraper cliffs against dark analyzer canvases while keeping clean diagonal slopes free of false positives.
  - Advises on `< floorDb` point-skip straight-line bridges (`spectrum-floor-skip-bridge`).
  - Wires `ui-spectrum` into `aim-bench gate new` for ALL profiles (`general`, `compressor`, and `eq`).

## [v0.12.3] — 2026-12-17

### Added
- **Active-State Reference Parity Gate (`ref-parity` + `gate new --ref-pictures --ref-inventory`)**
  - Extracts controls and labels from **populated/active-state** reference screenshots (`--extract ref-inventory.json`) so reference-based plugins are never designed from empty/idle initial screens (`REF_IDLE_ONLY` / `OUR_IDLE_ONLY`).
  - Validates every row in `ref-inventory.json` (`implemented` verified against our populated captures/source, or `intentionally_omitted` / `intentionally_changed` with a non-empty `reason`; rejects `pending` or lying `implemented` entries).
  - Computes visual feature coverage across populated reference vs. candidate screenshots (`ref-parity.json`, `REF-PARITY.md`, side-by-side `ref-parity-sheet.png`), failing builds below `min_coverage` (default `70%`).

## [v0.12.2] — 2026-12-17

### Added
- **Live Control Value Readout Standard (`ui-control-readouts` + `states.py --require_readout` + wired into `gate new`)**
  - Requires every knob, fader, and dual-thumb slider to expose a live moving numeric readout — either always visible (`ValueCell`/`readout`) or via a live hover/drag value callout bubble (e.g. `20ms`, `-3%`, `20Hz`).
  - Catches custom `paint()`/`mouseDrag()` controls missing per-control readouts or live hover bubbles, standard JUCE `Slider::NoTextBox` widgets lacking `setPopupDisplayEnabled(true)` or companion value labels, static labels like `"PRE ms"`, and sliders whose displayed number fails to change when moved (`states.py` `require_readout`).
  - Supports `accepted_numberless_controls` (`--accepted-numberless-control`) when a control is deliberately unnumbered.

## [v0.12.1] — 2026-12-17

### Added
- **Number Formatting Standard (`ui-value-formatting`, upgraded `params-hygiene`, `blocks/DaneNumbers.h`)**
  - Enforces ~3 significant digits (`0.10 ms`, `6.7 ms`, `16 ms`, `1.35 s`, `49.6 Hz`, `391 Hz`, `6.0 kHz`, `3.5:1`, `17:1`, `Q 0.48 / 9.15`), whole `%` from `10%`, `dB` and `LUFS` at 1 decimal with explicit `+` on positive gains (`+6.0 dB`, `+12.0 dB`), `0.0 dB` (never `-0.0`), and units on every readout (`BenchHost` now exports each parameter's `label` alongside `scale`).
  - Automatically protects bespoke musical note-division timing scales (`1/64` … `1/16` … `1`, dotted/triplet `1/8D` / `1/8T`, `2/1`, `4/1`) via `is_musical_note_scale()`.
  - Rejects bare frequency `k` shorthands (e.g. `3.3k` → `3.3 kHz`).
  - Bundles `app/blocks/DaneNumbers.h` (`dane::TidyFloat`, including `fmtLufs`) as a drop-in JUCE formatter that leaves parameter IDs, ranges, and sound untouched.
  - Adds `accepted_hardware_dials` (`--accepted-hardware-dial`) and `check_readout` gate controls (`check_readout: true` in `gate new`).
- **Button / Pill Text Centering Check (`ui-text-alignment` + wired into `ui-text` & `gate new`)**
  - Automatically detects pill/button labels jammed against a border or off-center horizontally/vertically in screenshots while ignoring multi-label containers and buttons with LED/chevron icons.
  - Warns when C++ button drawing routines use `Justification::centredLeft` or `left` on non-menu pills.
- **Section UI Consistency Check (`ui-section-consistency`)**
  - Verifies new modular sections/popovers reuse the plugin's canonical UI components rather than drifting into ad-hoc collapsed layouts (`accepted_deviations` for signed-off exceptions).
- **Preset Save UX Standard (`ui-presets-standard`)**
  - Adds `<none>` / subfolder / `+ New Folder...` folder-picker checks (`--require-folder-picker`), processor-level preset state persistence, tab-reset hygiene, and advisory support for `<Category>/<SECTION>/<name>` folder organization.

### Fixed
- **THD+N `-1 dBFS` Run-to-Run Variance (`bench.py`)**: Deduplicated `thdn_levels` (removed duplicate `-1` at the end of `range(-40, 0, 3)`) and paired duplicate metric keys by occurrence (`_indexed_flatten`), eliminating false diff reports when Oversampling and Lookahead are active.
- **EQ Visual Check False Positive (`eq-filter-behavior`)**: `_check_eq_bottom_clamp_visual()` now skips closed button/pill outlines (matching top edge or dual vertical walls) and supports optional `eq_rect`, while continuing to fail genuinely flattened Low Cut and High Cut EQ curves.

---

## [v0.12.0] — 2026-12-12
- Initial public release with `doctor` baseline audit, `limiter-stress` THD/IMD/true-peak comparison, `audio-baseline` gate check, Windows VST3 `BenchHost.exe` support, `ui-resize`, `ui-popups`, `eq-filter-behavior`, `ui-spectrum`, `ui-waveform`, `ui-presets-standard`, and `ui-chrome-standard`.
