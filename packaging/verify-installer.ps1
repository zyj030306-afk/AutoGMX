# Verify a produced installer: exists, non-trivial size, SHA256 matches its .sha256.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Dist = Join-Path $Root "dist"

$found = $false
foreach ($name in @("AutoGMX-Setup-x64.exe", "AutoGMX-Offline-Setup-x64.exe")) {
    $path = Join-Path $Dist $name
    if (-not (Test-Path -LiteralPath $path)) { continue }
    $found = $true
    $size = (Get-Item -LiteralPath $path).Length
    if ($size -lt 1MB) { throw "$name is suspiciously small ($size bytes)." }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLower()
    $sidecar = "$path.sha256"
    if (Test-Path -LiteralPath $sidecar) {
        $recorded = ((Get-Content -LiteralPath $sidecar) -split '\s+')[0].ToLower()
        if ($recorded -ne $hash) { throw "$name SHA256 mismatch: expected $recorded, got $hash" }
        Write-Host "[verify] $name OK ($size bytes, SHA256 verified)" -ForegroundColor Green
    } else {
        Write-Host "[verify] $name present ($size bytes); no .sha256 sidecar to compare" -ForegroundColor Yellow
    }
}
if (-not $found) { throw "No installer found in $Dist. Run build-offline-installer.ps1 or build-online-installer.ps1 (or build_installer.ps1 for Inno) first." }
Write-Host "[verify] done." -ForegroundColor Green
