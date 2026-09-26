@echo off
rem ============================================================================
rem  AutoGMX - one-click Windows build (double-click me)
rem
rem  Bakes the CURRENT source into a single-file EXE and publishes the required
rem  Windows ZIP + Linux TAR.GZ pair, each with a .sha256. PyInstaller cannot
rem  cross-compile, so this step must run on Windows; it needs Python 3.10-3.12
rem  with Tcl/Tk. Everything else (build venv, PyInstaller, EXE, archives) is
rem  automatic. Output lands in the dist\ folder next to this file.
rem ============================================================================
setlocal
cd /d "%~dp0"

echo.
echo   AutoGMX - building the Windows and Linux release pair...
echo   (first run downloads PyInstaller into a private build venv; please wait)
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-windows-exe.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo   Build FAILED with exit code %RC%. Read the messages above for the cause.
    echo   Most common fix: install Python 3.10-3.12 with the "tcl/tk and IDLE" option.
) else (
    echo   Build succeeded. See dist\release-v^<version^>\ for:
    echo     - AutoGMX-Windows-v^<version^>.zip
    echo     - AutoGMX-Linux-v^<version^>.tar.gz
)
echo.
pause
exit /b %RC%
