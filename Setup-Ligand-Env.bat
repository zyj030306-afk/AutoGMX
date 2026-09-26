@echo off
rem Install or repair the verified WSL ligand parameterization environment.
setlocal
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-AutoGMX.ps1" -LigandEnvironmentOnly %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo   WSL ligand environment passed all required checks.
) else (
    echo   Ligand environment setup is incomplete. Exit code %RC%.
)
echo.
pause
exit /b %RC%
