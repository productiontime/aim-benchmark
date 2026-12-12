# AIM Benchmark

AIM Benchmark is an audio plug-in QA toolkit for developers and AI-assisted build workflows. It runs repeatable audio and interface checks and writes reports that people, build scripts, and coding agents can review.

- **Audio baseline** checks opening gain, frequency response, harmonics, noise, and DC offset.
- **Limiter stress** compares distortion, intermodulation, and true-peak overshoot at stepped input levels.
- **VST3 measurement** hosts plug-ins offline and compares the same test signals across a candidate and reference.
- **Interface review** checks layout manifests for overlap, clipping, alignment, and hit targets. Source checks cover selected JUCE resize, EQ interaction, analyzer, and preset workflows.
- **Reports** include structured JSON, Markdown, plots, and offline HTML where supported.

## Preset save checks

Run the source audit on a JUCE plug-in project:

```powershell
.\aim-bench.cmd ui-presets-standard --source "C:\Path\To\PluginSource" --require-folder-picker --out .\reports\presets
```

The audit looks for an in-plug-in Save dialog, explicit overwrite confirmation,
feedback after a successful write, and active-preset state on the processor.
The strict folder check is enabled by default in new gate profiles. The audit
uses source patterns, so use its findings to guide a manual check in the plug-in.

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

This preview covers the core Windows VST3 and file-based checks. Apple Audio Units and BusCapture hardware loopback require macOS. The legacy macOS screenshot tools, external plug-in validator, and internal agent integrations have no Windows support in this preview. For comparisons using music, pass your own WAV with `--music`.

## Building the native host

From the `app` directory, use CMake and the Visual Studio C++ toolchain with a JUCE 8.0.12 checkout:

```powershell
cmake -S host -B build -A x64 "-DJUCE_DIR=C:\Path\To\JUCE"
cmake --build build --config Release
cmake --install build --config Release --prefix .
```

## License

AIM Benchmark is released under AGPL-3.0. See [LICENSE](LICENSE) and [JUCE-LICENSE.md](JUCE-LICENSE.md) for details.
