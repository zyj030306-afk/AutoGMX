# Remove build artifacts (safe to run any time). Does NOT touch source or user data.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

$targets = @(
    (Join-Path $Root "build"),
    (Join-Path $Root "dist"),
    (Join-Path $Root ".build-venv"),
    (Join-Path $Root ".build-venv-exe")
)
foreach ($target in $targets) {
    if (Test-Path -LiteralPath $target) {
        Write-Host "[clean] removing $target" -ForegroundColor Yellow
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}
Get-ChildItem -LiteralPath (Join-Path $Root "packaging") -Filter "*.spec.bak" -ErrorAction SilentlyContinue | Remove-Item -Force
Write-Host "[clean] done." -ForegroundColor Green
