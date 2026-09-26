@echo off
rem Official AutoGMX paired-platform release entry point.
rem A release succeeds only when both artifacts and their SHA-256 files pass verification:
rem   AutoGMX-Windows-v<version>.zip
rem   AutoGMX-Linux-v<version>.tar.gz
setlocal
cd /d "%~dp0"

echo.
echo   Building the required AutoGMX Windows + Linux release pair...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-windows-exe.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo   Paired release FAILED with exit code %RC%.
) else (
    echo   Paired release complete:
    echo     AutoGMX-Windows-v^<version^>.zip
    echo     AutoGMX-Linux-v^<version^>.tar.gz
)
echo.
pause
exit /b %RC%
