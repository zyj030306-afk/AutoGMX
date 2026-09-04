@echo off
rem ============================================================================
rem  AutoGMX - double-click this file.
rem  First run installs private Python and all scientific environments.
rem  Later runs open AutoGMX directly. After a required reboot, click it again.
rem  ASCII-only on purpose for reliable Windows console parsing.
rem ============================================================================
setlocal
cd /d "%~dp0"

echo.
echo   Starting AutoGMX...
echo   First setup can take a while; verified downloads and results are cached.
echo.

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-AutoGMX.ps1" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo   AutoGMX setup or launch did not finish. Exit code %RC%.
    echo   Read the message above. Re-running this file resumes completed steps.
    echo.
    pause
)
exit /b %RC%
