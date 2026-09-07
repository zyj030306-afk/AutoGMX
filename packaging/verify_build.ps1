# Verify the PyInstaller output before packaging the installer.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Dist = Join-Path $Root "dist\AutoGMX"

$required = @("AutoGMX.exe", "autogmx-cli.exe")
foreach ($name in $required) {
    $path = Join-Path $Dist $name
    if (-not (Test-Path -LiteralPath $path)) { throw "Missing build output: $path. Run build_windows.ps1 first." }
    Write-Host "[verify] found $name" -ForegroundColor Green
}

# Bundled data should be present (configs are needed at runtime).
$configs = Join-Path $Dist "configs"
if (-not (Test-Path -LiteralPath $configs)) {
    Write-Host "[verify] WARNING: bundled 'configs' not found; check autogmx.spec datas." -ForegroundColor Yellow
}

# Smoke-test the frozen CLI: 'analyze --help' must exit 0.
Write-Host "[verify] smoke-testing autogmx-cli.exe ..." -ForegroundColor Cyan
& (Join-Path $Dist "autogmx-cli.exe") analyze --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw "autogmx-cli.exe did not run cleanly (exit $LASTEXITCODE)." }
Write-Host "[verify] OK." -ForegroundColor Green
