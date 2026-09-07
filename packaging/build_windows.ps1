param(
    # Pass -DevMode to build even if tests fail (never for a release).
    [switch]$DevMode
)
# Freeze the AutoGMX GUI + CLI with PyInstaller into dist\AutoGMX\.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

function Find-Python {
    if ($env:AUTOGMX_BOOTSTRAP_PYTHON -and (Test-Path -LiteralPath $env:AUTOGMX_BOOTSTRAP_PYTHON)) { return $env:AUTOGMX_BOOTSTRAP_PYTHON }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in @("-3.12", "-3.11", "-3.10")) {
            $p = & py $v -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) { return ($p | Select-Object -Last 1) }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) { return (Get-Command python).Source }
    return $null
}

$Python = Find-Python
if (-not $Python) { throw "Python 3.10-3.12 not found. Install it (with tcl/tk) and retry." }

$BuildEnv = Join-Path $Root ".build-venv"
if (-not (Test-Path -LiteralPath (Join-Path $BuildEnv "Scripts\python.exe"))) {
    & $Python -m venv $BuildEnv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$Py = Join-Path $BuildEnv "Scripts\python.exe"

Write-Host "[build] installing dependencies..." -ForegroundColor Cyan
& $Py -m pip install --upgrade pip --disable-pip-version-check
& $Py -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Py -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements-build.txt")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[build] running tests..." -ForegroundColor Cyan
& $Py -m pytest -q
if ($LASTEXITCODE -ne 0) {
    if (-not $DevMode) { throw "Tests failed; refusing to build a release. Use -DevMode to override." }
    Write-Host "[build] tests failed but -DevMode set; continuing." -ForegroundColor Yellow
}

Write-Host "[build] running PyInstaller (packaging\autogmx.spec)..." -ForegroundColor Cyan
& $Py -m PyInstaller (Join-Path $Root "packaging\autogmx.spec") --noconfirm --clean
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$gui = Join-Path $Root "dist\AutoGMX\AutoGMX.exe"
$cli = Join-Path $Root "dist\AutoGMX\autogmx-cli.exe"
if (-not (Test-Path -LiteralPath $gui)) { throw "Build finished but $gui is missing." }
if (-not (Test-Path -LiteralPath $cli)) { throw "Build finished but $cli is missing." }
Write-Host "[build] OK: dist\AutoGMX\ (AutoGMX.exe + autogmx-cli.exe)" -ForegroundColor Green
