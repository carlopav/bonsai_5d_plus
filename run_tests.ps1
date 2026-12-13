<#
.SYNOPSIS
    Run the test suite on Blender's own Python, against the ifcopenshell and
    Bonsai that the add-on actually runs with.

.DESCRIPTION
    System Python has a different ifcopenshell (or none). This runs
    "<Blender>\<ver>\python\bin\python.exe -m pytest" with the Bonsai
    extension's site-packages on PYTHONPATH, which provides ifcopenshell,
    ifc5d, odfpy, the Bonsai core modules and pytest itself. Blender is not
    started.

.EXAMPLE
    .\run_tests.ps1                      # whole suite, Blender 5.3
    .\run_tests.ps1 -k tender -x         # any pytest arguments
    .\run_tests.ps1 -Blender 5.2         # another installed Blender
    .\run_tests.ps1 -Headless            # also the Blender-in-background tests
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Blender = "5.3",
    [switch]$Headless,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$python = "C:\Program Files\Blender Foundation\Blender $Blender\$Blender\python\bin\python.exe"
$site = Join-Path $env:APPDATA "Blender Foundation\Blender\$Blender\extensions\.local\lib\python3.13\site-packages"

if (-not (Test-Path $python)) { throw "Blender $Blender Python not found: $python" }
if (-not (Test-Path $site)) { throw "Bonsai extension site-packages not found: $site" }

$env:PYTHONPATH = $site
$env:PYTHONNOUSERSITE = "1"      # keep a system Python 3.13 user site out
$env:PYTHONDONTWRITEBYTECODE = "1"

Push-Location $root
try {
    & $python -m pytest @PytestArgs      # paths and options from pytest.ini
} finally {
    Pop-Location
}
$code = $LASTEXITCODE

if ($Headless) {
    $exe = "C:\Program Files\Blender Foundation\Blender $Blender\blender.exe"
    & $exe -b --python (Join-Path $root "tests\blender\run.py") -- @PytestArgs
    if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
}

exit $code
