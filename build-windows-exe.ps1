param(
    # Internal debugging only: build the EXE without publishing the required pair.
    [switch]$SkipArchives,
    # Optional explicit release version forwarded unchanged to Python entry points.
    [string]$ReleaseVersion
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$Python = $null
if ($env:AUTOGMX_BOOTSTRAP_PYTHON) {
    $Python = $env:AUTOGMX_BOOTSTRAP_PYTHON
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($selector in @("-3.12", "-3.11", "-3.10")) {
        $candidate = & py $selector -c "import sys, tkinter; assert sys.version_info >= (3, 10); tkinter.Tcl(); print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $candidate) {
            $Python = ($candidate | Select-Object -Last 1)
            break
        }
    }
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $candidate = (Get-Command python).Source
    & $candidate -c "import sys, tkinter; assert sys.version_info >= (3, 10); tkinter.Tcl()" 2>$null
    if ($LASTEXITCODE -eq 0) { $Python = $candidate }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) {
    throw @"
A Python 3.10-3.12 installation with working Tcl/Tk was not found.
PyInstaller cannot cross-compile, so the single EXE must be built on Windows.
Fix: install Python from https://www.python.org/downloads/ (tick "tcl/tk and IDLE"),
then re-run this script. To point at a specific interpreter set:
  set AUTOGMX_BOOTSTRAP_PYTHON=C:\path\to\python.exe
"@
}

$BuildEnv = Join-Path $Root ".build-venv-exe"
if (-not (Test-Path -LiteralPath (Join-Path $BuildEnv "Scripts\python.exe"))) {
    & $Python -m venv $BuildEnv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$BuildPython = Join-Path $BuildEnv "Scripts\python.exe"
& $BuildPython -c "import sys, tkinter; assert sys.version_info >= (3, 10); tkinter.Tcl()"
if ($LASTEXITCODE -ne 0) {
    throw "The existing .build-venv-exe is incompatible; delete it and rerun this script."
}
& $BuildPython -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements-build.txt")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 1) Bake the current source tree into the single-file EXE. build_windows_exe.py copies
#    the whole source into payload first, so the EXE always fuses the latest source.
Write-Host "`n[AutoGMX] Baking the current source into the single-file EXE ..." -ForegroundColor Cyan
$BuildArgs = @()
if ($PSBoundParameters.ContainsKey("ReleaseVersion")) {
    $BuildArgs += @("--release-version", $ReleaseVersion)
}
& $BuildPython (Join-Path $Root "packaging\build_windows_exe.py") @BuildArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 2) Publish the required Windows + Linux release pair atomically.
$Dist = Join-Path $Root "dist"
if (-not $SkipArchives) {
    $Version = (& $BuildPython -c "from pathlib import Path; import sys; sys.path.insert(0, str(Path('packaging').resolve())); from build_server_release import project_version; print(project_version(Path('.')))" | Select-Object -Last 1).Trim()
    if (-not $Version) { throw "Could not read the AutoGMX project version." }
    $ReleaseDir = Join-Path $Dist ("release-v" + $Version)
    Write-Host "`n[AutoGMX] Publishing required Windows + Linux release pair ..." -ForegroundColor Cyan
    & $BuildPython (Join-Path $Root "packaging\build_platform_releases.py") `
        --source-root $Root `
        --windows-artifact-dir $Dist `
        --output-dir $ReleaseDir @BuildArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "`n[AutoGMX] Done. Fused artifacts in $Dist :" -ForegroundColor Green
Get-ChildItem -LiteralPath $Dist -Recurse -File |
    Where-Object { $_.Name -match '^AutoGMX-(Setup|Windows|Linux)-v\d' } |
    Sort-Object Name |
    ForEach-Object { Write-Host ("  {0}  ({1:N0} bytes)" -f $_.Name, $_.Length) }
exit 0
