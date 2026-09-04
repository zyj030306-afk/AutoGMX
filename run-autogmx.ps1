$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

function Invoke-Probe([string]$Executable, [string[]]$Arguments) {
    $old = $ErrorActionPreference
    try { $ErrorActionPreference = "Continue"; $output = @(& $Executable @Arguments 2>$null); $code = $LASTEXITCODE }
    catch { $output = @(); $code = 1 }
    finally { $ErrorActionPreference = $old }
    [PSCustomObject]@{ Output = $output; ExitCode = $code }
}
function Test-Python([string]$Candidate) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate -PathType Leaf)) { return $false }
    return ((Invoke-Probe $Candidate @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)")).ExitCode -eq 0)
}
$Python = $null
if ($env:AUTOGMX_BOOTSTRAP_PYTHON -and (Test-Python $env:AUTOGMX_BOOTSTRAP_PYTHON)) { $Python = $env:AUTOGMX_BOOTSTRAP_PYTHON }
if (-not $Python -and (Get-Command py -ErrorAction SilentlyContinue)) {
    foreach ($selector in @("-3.16", "-3.15", "-3.14", "-3.13", "-3.12", "-3.11", "-3.10", "-3.9", "-3")) {
        $probe = Invoke-Probe "py" @($selector, "-c", "import sys; assert sys.version_info >= (3, 9); print(sys.executable)")
        if ($probe.ExitCode -eq 0 -and $probe.Output.Count -gt 0) {
            $candidate = ([string]($probe.Output | Select-Object -Last 1)).Trim()
            if (Test-Python $candidate) { $Python = $candidate; break }
        }
    }
}
if (-not $Python) {
    foreach ($name in @("python", "python3")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command -and (Test-Python $command.Source)) { $Python = $command.Source; break }
    }
}
if (-not $Python) { throw "AutoGMX bootstrap requires a probed Python 3.9 or newer." }
& $Python "$Root\launcher.py" @args
exit $LASTEXITCODE
