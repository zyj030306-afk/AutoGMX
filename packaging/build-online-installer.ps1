# Build the ONLINE NSIS installer: AutoGMX-Setup-x64.exe.
# Ships the frozen AutoGMX core; large optional components (Miniforge, a GROMACS
# download, the ligand Conda env) are fetched on first run by the app's audited
# downloader (SHA256-verified, resumable) rather than embedded here.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

$Version = (Get-Content (Join-Path $Root "version.py") |
    Select-String -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if (-not $Version) { throw "Could not read __version__ from version.py" }

if (-not (Test-Path -LiteralPath (Join-Path $Root "dist\AutoGMX\AutoGMX.exe"))) {
    Write-Host "[online] frozen app missing; running build_windows.ps1 first..." -ForegroundColor Cyan
    & (Join-Path $Root "packaging\build_windows.ps1")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$MakeNsis = $null
foreach ($c in @("${env:ProgramFiles(x86)}\NSIS\makensis.exe", "${env:ProgramFiles}\NSIS\makensis.exe")) {
    if (Test-Path -LiteralPath $c) { $MakeNsis = $c; break }
}
if (-not $MakeNsis -and (Get-Command makensis.exe -ErrorAction SilentlyContinue)) { $MakeNsis = (Get-Command makensis.exe).Source }
if (-not $MakeNsis) { throw "NSIS (makensis.exe) not found. Install from https://nsis.sourceforge.io/ and retry." }

$OutFile = Join-Path $Root "dist\AutoGMX-Setup-x64.exe"
Write-Host "[online] compiling NSIS -> $OutFile" -ForegroundColor Cyan
& $MakeNsis "/DAPP_VERSION=$Version" "/DPAYLOAD_DIR=$(Join-Path $Root 'dist\AutoGMX')" "/DOUT_FILE=$OutFile" (Join-Path $Root "packaging\installer.nsi")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not (Test-Path -LiteralPath $OutFile)) { throw "NSIS finished but $OutFile is missing." }

$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $OutFile).Hash.ToLower()
"$Hash  $(Split-Path $OutFile -Leaf)" | Set-Content -LiteralPath "$OutFile.sha256" -Encoding ascii
Write-Host "[online] OK -> $OutFile" -ForegroundColor Green
Write-Host "[online]   SHA256 $Hash"
