# Runtime and native dependencies

The Windows release bundles CPython 3.13.14 and the packages listed in
`requirements-windows.txt`. Their license notices are carried with the
runtime and package metadata in the download.

BenchHost uses [JUCE 8.0.12](https://github.com/juce-framework/JUCE/tree/29396c22c93392d6738e021b83196283d6e4d850)
under AGPL-3.0. The linked JUCE checkout contains the corresponding framework
source, including the included VST3 SDK and its notices. See `JUCE-LICENSE.md`.

`aim-bench decode` integrates with [Zword](https://github.com/sai2fast/zword)
(Apache-2.0) when installed separately on the user's machine; no Zword binaries
are bundled in this repository.
