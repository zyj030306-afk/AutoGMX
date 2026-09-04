$ErrorActionPreference = "Stop"
$InstallerArgs = @($args)
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

function Invoke-AutoGMXProbe([string]$Executable, [string[]]$Arguments) {
    $old = $ErrorActionPreference
    try { $ErrorActionPreference = "Continue"; $output = @(& $Executable @Arguments 2>$null); $code = $LASTEXITCODE }
    catch { $output = @(); $code = 1 }
    finally { $ErrorActionPreference = $old }
    [PSCustomObject]@{ Output = $output; ExitCode = $code }
}
function Test-AutoGMXPython([string]$Candidate) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate -PathType Leaf)) { return $false }
    return ((Invoke-AutoGMXProbe $Candidate @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)")).ExitCode -eq 0)
}
function Find-AutoGMXPython {
    if ($env:AUTOGMX_BOOTSTRAP_PYTHON -and (Test-AutoGMXPython $env:AUTOGMX_BOOTSTRAP_PYTHON)) { return $env:AUTOGMX_BOOTSTRAP_PYTHON }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($selector in @("-3.12", "-3.11", "-3.13", "-3.10", "-3.14", "-3.15", "-3.16", "-3")) {
            $probe = Invoke-AutoGMXProbe "py" @($selector, "-c", "import sys; assert sys.version_info >= (3, 10); print(sys.executable)")
            if ($probe.ExitCode -eq 0 -and $probe.Output.Count -gt 0) {
                $candidate = ([string]($probe.Output | Select-Object -Last 1)).Trim()
                if (Test-AutoGMXPython $candidate) { return $candidate }
            }
        }
    }
    $paths = @()
    foreach ($version in @("312", "311", "313", "310", "314")) {
        $paths += Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
        if ($env:ProgramFiles) { $paths += Join-Path $env:ProgramFiles "Python$version\python.exe" }
    }
    $pythonCoreRoot = Join-Path $env:LOCALAPPDATA "Python"
    if (Test-Path -LiteralPath $pythonCoreRoot) {
        $paths += @(Get-ChildItem -Path (Join-Path $pythonCoreRoot "pythoncore-*\python.exe") -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    }
    foreach ($candidate in $paths) { if (Test-AutoGMXPython $candidate) { return [string]$candidate } }
    foreach ($name in @("python", "python3")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command -and (Test-AutoGMXPython $command.Source)) { return $command.Source }
    }
    return $null
}

$Python = Find-AutoGMXPython
if ($Python) { & $Python "$Root\install.py" @InstallerArgs; exit $LASTEXITCODE }
if ($InstallerArgs -contains "--bootstrap-python") {
    $InstallerArgs = @($InstallerArgs | Where-Object { $_ -ne "--bootstrap-python" })
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Write-Error "winget was not found. Run AutoGMX.bat to use the private Python 3.12 bootstrap." }
    $old = $ErrorActionPreference
    try { $ErrorActionPreference = "Continue"; & winget install --id Python.Python.3.12 --exact --scope user --accept-package-agreements --accept-source-agreements; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $old }
    if ($code -ne 0) { exit $code }
    $Python = Find-AutoGMXPython
    if (-not $Python) { Write-Error "Python was installed but was not detected. Open a new terminal and retry." }
    & $Python "$Root\install.py" @InstallerArgs
    exit $LASTEXITCODE
}
Write-Error "Python 3.10+ is required for direct CLI bootstrap. Run AutoGMX.bat to use the private Python 3.12 bootstrap, or set AUTOGMX_BOOTSTRAP_PYTHON."
