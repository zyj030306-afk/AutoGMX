# Compile the Inno Setup installer into dist\AutoGMX-Setup-x64.exe, with a report.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

# Version comes from version.py (single source of truth).
$Version = (Get-Content (Join-Path $Root "version.py") |
    Select-String -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if (-not $Version) { throw "Could not read __version__ from version.py" }
Write-Host "[installer] version $Version" -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath (Join-Path $Root "dist\AutoGMX\AutoGMX.exe"))) {
    throw "dist\AutoGMX\AutoGMX.exe not found. Run build_windows.ps1 (and verify_build.ps1) first."
}

# Locate the Inno Setup compiler (ISCC.exe).
$Iscc = $null
foreach ($candidate in @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe")) {
    if (Test-Path -LiteralPath $candidate) { $Iscc = $candidate; break }
}
if (-not $Iscc -and (Get-Command ISCC.exe -ErrorAction SilentlyContinue)) { $Iscc = (Get-Command ISCC.exe).Source }
if (-not $Iscc) {
    throw "Inno Setup 6 (ISCC.exe) was not found. Install from https://jrsoftware.org/isdl.php and retry."
}

Write-Host "[installer] compiling with $Iscc ..." -ForegroundColor Cyan
& $Iscc "/DAppVersion=$Version" (Join-Path $Root "packaging\installer.iss")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$Setup = Join-Path $Root "dist\AutoGMX-Setup-x64.exe"
if (-not (Test-Path -LiteralPath $Setup)) { throw "Inno Setup finished but $Setup is missing." }

# SHA256 + build report.
$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Setup).Hash.ToLower()
"$Hash  AutoGMX-Setup-x64.exe" | Set-Content -LiteralPath "$Setup.sha256" -Encoding ascii
$commit = ""
try { $commit = (& git -C $Root rev-parse --short HEAD 2>$null) } catch { $commit = "" }
$report = [ordered]@{
    product           = "AutoGMX"
    version           = $Version
    installer         = $Setup
    sha256            = $Hash
    git_commit        = $commit
    built_utc         = (Get-Date).ToUniversalTime().ToString("o")
    python            = (& (Join-Path $Root ".build-venv\Scripts\python.exe") --version 2>&1 | Out-String).Trim()
    inno_setup        = $Iscc
}
$report | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Root "dist\windows-installer-report.json") -Encoding utf8
Write-Host "[installer] OK -> $Setup" -ForegroundColor Green
Write-Host "[installer]   SHA256 $Hash"
