param(
    [Parameter(Mandatory)]
    [string]$JuceSource,
    [string]$CMake = "cmake"
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$juce = (Resolve-Path -LiteralPath $JuceSource).Path
$build = Join-Path $root "app/build"

& $CMake -S (Join-Path $root "app/host") -B $build -A x64 "-DJUCE_DIR=$juce"
if ($LASTEXITCODE) { throw "CMake configuration failed ($LASTEXITCODE)" }
& $CMake --build $build --config Release --parallel
if ($LASTEXITCODE) { throw "Native build failed ($LASTEXITCODE)" }
& $CMake --install $build --config Release --prefix (Join-Path $root "app")
if ($LASTEXITCODE) { throw "Native installation failed ($LASTEXITCODE)" }
