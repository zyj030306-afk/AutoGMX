# AutoGMX visual installer wrapper.
# Python discovery/bootstrap is single-sourced in Start-AutoGMX.ps1.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
& (Join-Path $Root "Start-AutoGMX.ps1") -Wizard
exit $LASTEXITCODE
