@echo off
rem Install and verify every AutoGMX environment without launching the app.
setlocal
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-AutoGMX.ps1" -InstallOnly %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo   AutoGMX complete installation passed.
) else (
    echo   Installation is not complete. Exit code %RC%. Re-run to resume.
)
echo.
pause
exit /b %RC%
