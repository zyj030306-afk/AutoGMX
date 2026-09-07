@echo off
rem ============================================================================
rem  AutoGMX - one-click Windows build (double-click me)
rem
rem  Bakes the CURRENT source into a single-file EXE and repackages the release
rem  zips (Windows EXE zip + source zip, each with a .sha256). PyInstaller cannot
rem  cross-compile, so this step must run on Windows; it needs Python 3.10-3.12
rem  with Tcl/Tk. Everything else (build venv, PyInstaller, EXE, archives) is
rem  automatic. Output lands in the dist\ folder next to this file.
rem ============================================================================
setlocal
cd /d "%~dp0"

echo.
echo   AutoGMX - building the fully-fused single-file EXE and release archives...
echo   (first run downloads PyInstaller into a private build venv; please wait)
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-windows-exe.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo   Build FAILED with exit code %RC%. Read the messages above for the cause.
    echo   Most common fix: install Python 3.10-3.12 with the "tcl/tk and IDLE" option.
) else (
    echo   Build succeeded. See the dist\ folder for:
    echo     - AutoGMX-Setup-v^<version^>.exe   ^(clickable installer, current source baked in^)
    echo     - AutoGMX-Windows-v^<version^>.zip  ^(release zip^)
    echo     - AutoGMX-Source-v^<version^>.zip   ^(source zip^)
)
echo.
pause
exit /b %RC%
