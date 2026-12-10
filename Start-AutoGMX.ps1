# AutoGMX one-click bootstrap, complete installer, resume, and launcher.
# Keep this file ASCII-only for Windows PowerShell 5.1 compatibility.
param(
    [switch]$Wizard,
    [switch]$InstallOnly,
    [switch]$LigandEnvironmentOnly,
    [switch]$ForceRepair,
    [switch]$Elevated,
    [Alias("RuntimePrefix")][string]$InstallRoot
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$env:AUTOGMX_APP_ROOT = $Root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
try {
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [Console]::InputEncoding = $utf8
    [Console]::OutputEncoding = $utf8
    $OutputEncoding = $utf8
} catch { }

function Get-AutoGMXLocalRoot {
    $base = $env:LOCALAPPDATA
    if (-not $base) { $base = Join-Path $env:USERPROFILE "AppData\Local" }
    return (Join-Path $base "AutoGMX")
}

function Invoke-AutoGMXNativeProbe {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $output = @(& $Executable @Arguments 2>$null)
        $exitCode = $LASTEXITCODE
    } catch {
        $output = @()
        $exitCode = 1
    } finally {
        $ErrorActionPreference = $oldPreference
    }
    return [PSCustomObject]@{ Output = $output; ExitCode = $exitCode }
}

function Invoke-AutoGMXNative {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $failureDetails = [System.Collections.Generic.Queue[string]]::new()
        & $Executable @Arguments 2>&1 | ForEach-Object {
            $failureDetails.Enqueue([string]$_)
            if ($failureDetails.Count -gt 32) { [void]$failureDetails.Dequeue() }
            Write-Host ([string]$_)
        }
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldPreference
    }
    if ($exitCode -ne 0) {
        $detail = $failureDetails -join [Environment]::NewLine
        if ($detail -match "No space left on device|disk full") {
            throw "Insufficient space for private Python. Use AutoGMX.bat -RuntimePrefix D:\AutoGMX or another drive with space."
        }
        if ($detail -match "Failed to fetch shard index|does not exist \(perhaps a typo or a missing channel") {
            throw "Conda-forge's index is unavailable after retry. Check the connection or HTTPS proxy and re-run AutoGMX.bat."
        }
        throw "Command failed with exit code $exitCode`: $Executable"
    }
}

function Invoke-AutoGMXPythonProbe([string]$Python, [string]$Code) {
    $previousPath = $env:Path
    try {
        Add-AutoGMXPythonDllPath $Python
        return (Invoke-AutoGMXNativeProbe -Executable $Python -Arguments @("-I", "-c", $Code))
    } finally { $env:Path = $previousPath }
}

function Add-AutoGMXPythonDllPath([string]$Python) {
    $library = Join-Path (Split-Path -Parent $Python) "Library\bin"
    if (Test-Path -LiteralPath $library -PathType Container) {
        $env:Path = "$library;$env:Path"
    }
}

function Test-AutoGMXPython([string]$Candidate, [bool]$RequireTk = $true) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate -PathType Leaf)) { return $false }
    $code = if ($RequireTk) {
        "import sys, tkinter; tkinter.Tcl(); raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    } else {
        "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    }
    return ((Invoke-AutoGMXPythonProbe $Candidate $code).ExitCode -eq 0)
}

function Test-AutoGMXScientificPython([string]$Candidate) {
    if (-not (Test-AutoGMXPython $Candidate $true)) { return $false }
    $code = "import yaml,numpy,scipy,pandas,matplotlib,seaborn,plotly,PIL,jinja2,markdown,MDAnalysis,imageio,imageio_ffmpeg; from PySide6.QtWidgets import QApplication"
    return ((Invoke-AutoGMXPythonProbe $Candidate $code).ExitCode -eq 0)
}

function Write-AutoGMXJson([string]$Path, [object]$Payload) {
    $parent = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $temporary = "$Path.tmp"
    $Payload | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $temporary -Encoding UTF8
    Move-Item -Force -LiteralPath $temporary -Destination $Path
}

function Test-AutoGMXFileHash([string]$Path, [string]$Expected) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    return ($actual -eq $Expected.ToLowerInvariant())
}

function Test-AutoGMXInstallRecorded([string]$Prefix) {
    $marker = Join-Path $Prefix "install\installation.json"
    if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { return $false }
    $report = Join-Path $Prefix "install\installation-report.json"
    if (-not (Test-Path -LiteralPath $report -PathType Leaf)) { return $false }
    try { return [bool]((Get-Content -Raw -Encoding UTF8 -LiteralPath $report | ConvertFrom-Json).success) }
    catch { return $false }
}

function Test-AutoGMXRecordedGromacs([string]$Prefix) {
    $marker = Join-Path $Prefix "install\installation.json"
    try { $record = Get-Content -Raw -Encoding UTF8 -LiteralPath $marker | ConvertFrom-Json }
    catch { return $false }
    if ([string]$record.mode -eq "docker") { return $true }
    $candidate = [string]$record.gromacs_command
    if (-not $candidate) { return $false }
    if ([IO.Path]::IsPathRooted($candidate)) {
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $false }
    } else {
        try { $candidate = [string](Get-Command $candidate -ErrorAction Stop).Source }
        catch { return $false }
    }
    $probe = Invoke-AutoGMXNativeProbe -Executable $candidate -Arguments @("--version")
    if ($probe.ExitCode -ne 0) { return $false }
    $text = ($probe.Output -join [Environment]::NewLine)
    $match = [regex]::Match($text, "(?i)GROMACS(?:\s+version)?[^0-9]*([0-9]{4})")
    return ($match.Success -and ([int]$match.Groups[1].Value -ge 2024))
}

function Test-AutoGMXRecordedWslRuntime([string]$Prefix) {
    $marker = Join-Path $Prefix "install\installation.json"
    try { $record = Get-Content -Raw -Encoding UTF8 -LiteralPath $marker | ConvertFrom-Json }
    catch { return $false }
    if ([string]$record.installed_system -ne "Linux") { return $false }
    $distribution = [string]$record.wsl_distribution
    $environmentPrefix = [string]$record.environment_prefix
    $gmx = [string]$record.gromacs_command
    if (-not $distribution -or -not $environmentPrefix -or -not $gmx) { return $false }
    try { $wsl = [string](Get-Command "wsl.exe" -ErrorAction Stop).Source }
    catch { return $false }
    $linuxPython = $environmentPrefix.TrimEnd("/") + "/bin/python"
    $pythonCode = "import os; os.environ['QT_QPA_PLATFORM']='offscreen'; import yaml,numpy,pandas,matplotlib,jinja2; from PySide6.QtWidgets import QApplication; from app.gui.theme import apply_theme,cjk_font_status; app=QApplication([]); apply_theme(app); raise SystemExit(0 if cjk_font_status(app)['ok'] else 3)"
    $pythonProbe = Invoke-AutoGMXNativeProbe -Executable $wsl -Arguments @(
        "-d", $distribution, "--", $linuxPython, "-c", $pythonCode
    )
    if ($pythonProbe.ExitCode -ne 0) { return $false }
    $gmxProbe = Invoke-AutoGMXNativeProbe -Executable $wsl -Arguments @(
        "-d", $distribution, "--", $gmx, "--version"
    )
    if ($gmxProbe.ExitCode -ne 0) { return $false }
    $text = ($gmxProbe.Output -join [Environment]::NewLine)
    $match = [regex]::Match($text, "(?i)GROMACS(?:\s+version)?[^0-9]*([0-9]{4})")
    return ($match.Success -and ([int]$match.Groups[1].Value -ge 2024))
}

function Test-AutoGMXInstallIsWsl([string]$Prefix) {
    $marker = Join-Path $Prefix "install\installation.json"
    try {
        return ([string]((Get-Content -Raw -Encoding UTF8 -LiteralPath $marker | ConvertFrom-Json).installed_system) -eq "Linux")
    } catch { return $false }
}

function Test-AutoGMXWindowsGmxProxy([string]$Prefix) {
    $recordPath = Join-Path $Prefix "install\windows-gmx-proxy.json"
    if (-not (Test-Path -LiteralPath $recordPath -PathType Leaf)) { return $false }
    try { $record = Get-Content -Raw -Encoding UTF8 -LiteralPath $recordPath | ConvertFrom-Json }
    catch { return $false }
    $command = [string]$record.command
    $bin = [string]$record.bin_directory
    if (-not $command -or -not $bin -or -not (Test-Path -LiteralPath $command -PathType Leaf)) { return $false }
    $userPath = [string][Environment]::GetEnvironmentVariable("Path", "User")
    foreach ($item in ($userPath -split ";")) {
        if ($item -and $item.TrimEnd("\") -ieq $bin.TrimEnd("\")) { return $true }
    }
    return $false
}

function Test-AutoGMXInstallComplete([string]$Prefix) {
    if (-not (Test-AutoGMXInstallRecorded $Prefix)) { return $false }
    $marker = Join-Path $Prefix "install\installation.json"
    try { $record = Get-Content -Raw -Encoding UTF8 -LiteralPath $marker | ConvertFrom-Json }
    catch { return $false }
    if ([string]$record.mode -eq "docker") { return $true }
    if ([string]$record.installed_system -eq "Linux") {
        # Legacy releases could install the whole GUI and GROMACS inside WSL,
        # which made file dialogs browse Linux paths.  Treat that record as a
        # migration candidate so the visual installer creates a host-native
        # Windows GUI/GROMACS runtime instead of silently reopening WSL.
        return $false
    }
    return [bool]((Get-AutoGMXInstalledPython $Prefix) -and (Test-AutoGMXRecordedGromacs $Prefix))
}

function Get-AutoGMXRuntimePrefix {
    if ($InstallRoot) { return [IO.Path]::GetFullPath($InstallRoot) }
    if ($env:AUTOGMX_RUNTIME_PREFIX) {
        return [IO.Path]::GetFullPath($env:AUTOGMX_RUNTIME_PREFIX)
    }
    $localRuntime = Join-Path (Get-AutoGMXLocalRoot) "runtime"
    $coLocated = Join-Path $Root "runtime"
    if (Test-AutoGMXInstallRecorded $coLocated) { return $coLocated }
    $pointer = Join-Path (Get-AutoGMXLocalRoot) "runtime-location.json"
    if (Test-Path -LiteralPath $pointer -PathType Leaf) {
        try {
            $recorded = [string]((Get-Content -Raw -Encoding UTF8 -LiteralPath $pointer | ConvertFrom-Json).runtime_prefix)
            if ($recorded -and (Test-AutoGMXInstallRecorded $recorded)) { return $recorded }
        } catch { }
    }
    if (-not (Test-AutoGMXInstallRecorded $localRuntime)) {
        try {
            $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($localRuntime))
            $lowSpace = $drive.AvailableFreeSpace -lt 5GB
        } catch { $lowSpace = $false }
        $needsAscii = $localRuntime -match '[^\x00-\x7F]'
        if ($lowSpace -or $needsAscii) {
            if ($lowSpace) {
                Write-Host "The default install drive has less than 5 GiB free." -ForegroundColor Yellow
            }
            if ($needsAscii) {
                Write-Host "Micromamba requires an ASCII package-cache path on Windows." -ForegroundColor Yellow
            }
            $choice = Read-Host "Enter a short installation path using English letters (for example D:\AutoGMX)"
            if ($choice.Trim()) { return [IO.Path]::GetFullPath($choice.Trim().Trim('"')) }
            if ($needsAscii) {
                throw "Select a short ASCII path, for example: AutoGMX.bat -RuntimePrefix D:\AutoGMX"
            }
        }
    }
    return $localRuntime
}

function Get-AutoGMXInstalledPython([string]$Prefix) {
    $marker = Join-Path $Prefix "install\installation.json"
    if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { return $null }
    try {
        $environmentPrefix = [string]((Get-Content -Raw -Encoding UTF8 -LiteralPath $marker | ConvertFrom-Json).environment_prefix)
        if ($environmentPrefix) {
            $candidate = Join-Path $environmentPrefix "python.exe"
            if (Test-AutoGMXScientificPython $candidate) { return $candidate }
        }
    } catch { }
    return $null
}

function Get-AutoGMXBootstrapPython([string]$Prefix) {
    $bootstrapRoot = Join-Path $Prefix "bootstrap"
    $environmentRoot = Join-Path $bootstrapRoot "python-3.14"
    $python = Join-Path $environmentRoot "python.exe"
    $record = Join-Path $bootstrapRoot "bootstrap-installation.json"
    $legacy = Join-Path (Get-AutoGMXLocalRoot) "bootstrap\python\python.exe"
    foreach ($candidate in @($python, $legacy)) {
        if (Test-AutoGMXPython $candidate $true) {
            Write-Host "Reusing private bootstrap Python: $candidate" -ForegroundColor DarkGray
            return $candidate
        }
    }

    if ($bootstrapRoot -match '[^\x00-\x7F]') {
        throw "The private Conda cache path contains non-ASCII characters. Run AutoGMX.bat -RuntimePrefix D:\AutoGMX, or select another short ASCII path."
    }
    Write-Host "A private Python environment is required for the installer." -ForegroundColor Yellow
    Write-Host "Setup may download Micromamba from GitHub and Python/Tcl/Tk from conda-forge."
    Write-Host "Installation directory: $environmentRoot"
    if ((Read-Host "Allow download and installation? [y/N]") -notmatch '^(y|yes)$') {
        return $null
    }
    New-Item -ItemType Directory -Force -Path $bootstrapRoot | Out-Null
    try {
        Write-AutoGMXJson $record ([ordered]@{
            schema_version = 1; status = "IN_PROGRESS"; checked_utc = [DateTime]::UtcNow.ToString("o")
            detail = "Creating a private Python bootstrap environment."; environment_prefix = $environmentRoot
        })
        $manifestPath = Join-Path $Root "config\download_manifest.yaml"
        $manifest = Get-Content -Raw -Encoding UTF8 -LiteralPath $manifestPath | ConvertFrom-Json
        $spec = $manifest.artifacts.micromamba
        $asset = [string]$spec.assets.'win-64'
        $checksumProperty = $spec.sha256.PSObject.Properties | Where-Object { $_.Name -eq $asset } | Select-Object -First 1
        $expected = if ($checksumProperty) { [string]$checksumProperty.Value } else { "" }
        if (-not $asset -or $expected.Length -ne 64) { throw "Invalid pinned Windows Micromamba manifest entry." }

        $mamba = Join-Path $bootstrapRoot "bin\micromamba.exe"
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $mamba) | Out-Null
        if ((Test-Path -LiteralPath $mamba) -and -not (Test-AutoGMXFileHash $mamba $expected)) {
            Remove-Item -Force -LiteralPath $mamba
        }
        if (-not (Test-Path -LiteralPath $mamba -PathType Leaf)) {
            $bundled = Join-Path $Root ("vendor\micromamba\" + $asset)
            if (Test-Path -LiteralPath $bundled -PathType Leaf) {
                if (-not (Test-AutoGMXFileHash $bundled $expected)) {
                    throw "The bundled Micromamba checksum does not match the pinned manifest."
                }
                Copy-Item -Force -LiteralPath $bundled -Destination $mamba
            } else {
                $cache = Join-Path $bootstrapRoot "downloads"
                New-Item -ItemType Directory -Force -Path $cache | Out-Null
                $download = Join-Path $cache $asset
                if ((Test-Path -LiteralPath $download) -and -not (Test-AutoGMXFileHash $download $expected)) {
                    Remove-Item -Force -LiteralPath $download
                }
                if (-not (Test-Path -LiteralPath $download -PathType Leaf)) {
                    $partial = "$download.part"
                    if (Test-Path -LiteralPath $partial) { Remove-Item -Force -LiteralPath $partial }
                    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                    $url = "https://github.com/mamba-org/micromamba-releases/releases/download/$($spec.version)/$asset"
                    Write-Host "Downloading the verified private Python bootstrap..." -ForegroundColor Cyan
                    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $partial
                    if (-not (Test-AutoGMXFileHash $partial $expected)) {
                        Remove-Item -Force -LiteralPath $partial
                        throw "Downloaded Micromamba checksum verification failed."
                    }
                    Move-Item -Force -LiteralPath $partial -Destination $download
                }
                Copy-Item -Force -LiteralPath $download -Destination $mamba
            }
        }
        if (-not (Test-AutoGMXFileHash $mamba $expected)) { throw "Private Micromamba checksum verification failed." }

        $mambaRoot = Join-Path $bootstrapRoot "mamba-root"
        $packageCache = Join-Path $bootstrapRoot "p"
        $temp = Join-Path $Prefix "tmp"
        New-Item -ItemType Directory -Force -Path $mambaRoot, $packageCache, $temp | Out-Null
        $env:MAMBA_ROOT_PREFIX = $mambaRoot
        $env:CONDA_PKGS_DIRS = $packageCache
        $env:MAMBA_OFFLINE = "false"
        $env:CONDA_SUBDIR = "win-64"
        $env:TEMP = $temp
        $env:TMP = $temp
        Write-Host "Installing private Python 3.14 and Tcl/Tk..." -ForegroundColor Cyan
        # Send Micromamba progress to the host only.  If native stdout is left
        # on the success pipeline, PowerShell also returns it from this
        # function and $Python becomes "<all progress text> <python.exe>".
        Invoke-AutoGMXNative $mamba @(
            "create", "-y", "-r", $mambaRoot, "-p", $environmentRoot,
            "--no-rc", "--override-channels", "-c", "https://conda.anaconda.org/conda-forge",
            "--retry-clean-cache", "python=3.14", "tk"
        ) | Out-Host
        if (-not (Test-AutoGMXPython $python $true)) { throw "Private Python was created but its Tcl/Tk probe failed." }
        Write-AutoGMXJson $record ([ordered]@{
            schema_version = 1; status = "PASS"; checked_utc = [DateTime]::UtcNow.ToString("o")
            detail = "Private Python 3.14 and Tcl/Tk are ready."; environment_prefix = $environmentRoot
            python = $python; micromamba = $mamba; micromamba_sha256 = $expected
        })
        return $python
    } catch {
        Write-AutoGMXJson $record ([ordered]@{
            schema_version = 1; status = "FAIL"; checked_utc = [DateTime]::UtcNow.ToString("o")
            detail = [string]$_.Exception.Message; environment_prefix = $environmentRoot
        })
        throw
    }
}

function Test-AutoGMXAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Restart-AutoGMXElevated {
    Write-Host "Windows approval is required to enable or install WSL2." -ForegroundColor Yellow
    $arguments = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"{0}"' -f $PSCommandPath), "-Elevated"
    )
    if ($Wizard) { $arguments += "-Wizard" }
    if ($InstallOnly) { $arguments += "-InstallOnly" }
    if ($LigandEnvironmentOnly) { $arguments += "-LigandEnvironmentOnly" }
    if ($ForceRepair) { $arguments += "-ForceRepair" }
    if ($RuntimePrefix) { $arguments += @("-RuntimePrefix", ('"{0}"' -f $RuntimePrefix)) }
    $process = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -ArgumentList ($arguments -join " ") -Verb RunAs -Wait -PassThru -WorkingDirectory $Root
    exit $process.ExitCode
}

function Get-AutoGMXInstallPlan([string]$Python, [string]$RuntimePrefix) {
    $installer = Join-Path $Root "install.py"
    $arguments = @(
        "-u", $installer, "plan", "--mode", "auto", "--prefix", $RuntimePrefix,
        "--gromacs-version", "latest", "--with-ligand-environment"
    )
    $oldPreference = $ErrorActionPreference
    $oldAsciiJson = $env:AUTOGMX_ASCII_JSON
    try {
        $ErrorActionPreference = "Continue"
        # PowerShell 5.1 can otherwise decode UTF-8 Chinese with the OEM code
        # page and consume a JSON quote. ASCII \u escapes are parse-safe.
        $env:AUTOGMX_ASCII_JSON = "1"
        $output = @(& $Python @arguments)
        $exitCode = $LASTEXITCODE
    } finally {
        if ($null -eq $oldAsciiJson) {
            Remove-Item Env:\AUTOGMX_ASCII_JSON -ErrorAction SilentlyContinue
        } else {
            $env:AUTOGMX_ASCII_JSON = $oldAsciiJson
        }
        $ErrorActionPreference = $oldPreference
    }
    if ($exitCode -ne 0) { throw "AutoGMX could not create an installation plan (exit $exitCode)." }
    return (($output -join [Environment]::NewLine) | ConvertFrom-Json)
}

function Invoke-AutoGMXInstaller([string]$Python, [string[]]$Arguments) {
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        # Keep live installer/progress output visible without allowing those
        # lines to join the function's return pipeline and corrupt $exitCode.
        & $Python -u (Join-Path $Root "install.py") @Arguments | Out-Host
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldPreference
    }
}

function Start-AutoGMXApplication([string]$Python, [string]$RuntimePrefix) {
    $pythonw = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
    if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { $pythonw = $Python }
    $env:AUTOGMX_RUNTIME_PREFIX = $RuntimePrefix
    $logDirectory = Join-Path $RuntimePrefix "logs"
    New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
    Write-Host "Launching AutoGMX..." -ForegroundColor Green
    $process = Start-Process -FilePath $pythonw `
        -ArgumentList ('"{0}" gui' -f (Join-Path $Root "launcher.py")) `
        -WorkingDirectory $Root `
        -RedirectStandardOutput (Join-Path $logDirectory "launch.out.log") `
        -RedirectStandardError (Join-Path $logDirectory "launch.err.log") `
        -PassThru
    Start-Sleep -Seconds 3
    if ($process.HasExited -and $process.ExitCode -ne 0) {
        Write-Host "The main window could not start. Opening the visual repair/check page..." -ForegroundColor Yellow
        Start-AutoGMXVisualInstaller $Python $RuntimePrefix
    }
}

function Start-AutoGMXVisualInstaller([string]$Python, [string]$RuntimePrefix) {
    $pythonw = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
    if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { $pythonw = $Python }
    $env:AUTOGMX_RUNTIME_PREFIX = $RuntimePrefix
    $logDirectory = Join-Path $RuntimePrefix "logs"
    New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
    Write-Host "Opening the AutoGMX visual installer with live checks and progress..." -ForegroundColor Cyan
    Start-Process -FilePath $pythonw `
        -ArgumentList ('"{0}"' -f (Join-Path $Root "visual_installer.py")) `
        -WorkingDirectory $Root `
        -RedirectStandardError (Join-Path $logDirectory "visual-installer.err.log") `
        -Wait
}

try {
    $RuntimePrefix = Get-AutoGMXRuntimePrefix
    $env:AUTOGMX_RUNTIME_PREFIX = $RuntimePrefix
    if ($Wizard) {
        # MaintenanceWizardUsesBootstrap: the maintenance UI must remain
        # outside the private environment that it may be asked to delete.
        $bootstrapResults = @(Get-AutoGMXBootstrapPython $RuntimePrefix)
        $Python = [string]($bootstrapResults | Select-Object -Last 1)
    } else {
        $Python = Get-AutoGMXInstalledPython $RuntimePrefix
        if (-not $Python) {
            $bootstrapResults = @(Get-AutoGMXBootstrapPython $RuntimePrefix)
            $Python = [string]($bootstrapResults | Select-Object -Last 1)
        }
    }
    if (-not $Python) {
        Write-Host "AutoGMX setup was skipped."
        exit 0
    }
    if (-not (Test-AutoGMXPython $Python $true)) {
        throw "The selected private bootstrap Python path is invalid: $Python"
    }
    $env:AUTOGMX_BOOTSTRAP_PYTHON = $Python
    Add-AutoGMXPythonDllPath $Python
    Write-Host "Using private bootstrap Python: $Python" -ForegroundColor DarkGray

    if ($Wizard) {
        $pythonw = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
        if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { $pythonw = $Python }
        Start-Process -FilePath $pythonw -ArgumentList ('"{0}"' -f (Join-Path $Root "visual_installer.py")) -WorkingDirectory $Root
        exit 0
    }

    if ($LigandEnvironmentOnly) {
        if (-not (Test-AutoGMXAdministrator)) { Restart-AutoGMXElevated }
        $ligandArgs = @("install-ligand-environment", "--prefix", $RuntimePrefix, "--allow-admin")
        if ($ForceRepair) { $ligandArgs += "--force" }
        exit (Invoke-AutoGMXInstaller $Python $ligandArgs)
    }

    $recordedInstall = Test-AutoGMXInstallRecorded $RuntimePrefix
    $installed = Test-AutoGMXInstallComplete $RuntimePrefix
    if ($recordedInstall -and -not $installed) {
        Write-Host "The recorded installation is stale or damaged. AutoGMX will repair and re-check it." -ForegroundColor Yellow
    }
    if ($ForceRepair) { $installed = $false }
    if (-not $installed -and -not $InstallOnly) {
        # Normal double-click is fully visual. The GUI runs install.py and shows
        # durable percentage/check events; closing it never starts a CLI install.
        Start-AutoGMXVisualInstaller $Python $RuntimePrefix
        if (-not (Test-AutoGMXInstallComplete $RuntimePrefix)) {
            Write-Host "The visual installer was closed before setup finished. Progress is saved; double-click AutoGMX.bat to continue." -ForegroundColor Yellow
            exit 0
        }
        Write-Host "Installation and checks passed. Launch AutoGMX from the installer or double-click AutoGMX.bat again." -ForegroundColor Green
        exit 0
    }
    if (-not $installed) {
        Write-Host "Preparing the complete AutoGMX environment..." -ForegroundColor Cyan
        $plan = Get-AutoGMXInstallPlan $Python $RuntimePrefix
        Write-Host ("Selected installation mode: " + [string]$plan.mode) -ForegroundColor DarkGray
        if ([bool]$plan.requires_admin -and -not (Test-AutoGMXAdministrator)) {
            Restart-AutoGMXElevated
        }
        $installArgs = @(
            "install", "--mode", "auto", "--prefix", $RuntimePrefix, "--yes",
            "--allow-admin", "--configure-path", "--gromacs-version", "latest", "--with-ligand-environment"
        )
        if ($ForceRepair) { $installArgs += "--force-ligand-environment" }
        $exitCode = Invoke-AutoGMXInstaller $Python $installArgs
        if ($exitCode -ne 0 -or -not (Test-AutoGMXInstallComplete $RuntimePrefix)) {
            $ligandRecord = Join-Path $RuntimePrefix "install\wsl-ligand-environment.json"
            $status = ""
            if (Test-Path -LiteralPath $ligandRecord -PathType Leaf) {
                try { $status = [string]((Get-Content -Raw -Encoding UTF8 -LiteralPath $ligandRecord | ConvertFrom-Json).status) }
                catch { }
            }
            if (-not $status) {
                $wslRecord = Join-Path $RuntimePrefix "install\wsl-installation-state.json"
                if (Test-Path -LiteralPath $wslRecord -PathType Leaf) {
                    try { $status = [string]((Get-Content -Raw -Encoding UTF8 -LiteralPath $wslRecord | ConvertFrom-Json).status) }
                    catch { }
                }
            }
            if ($status -eq "PENDING_REBOOT") {
                Write-Host "WSL2 installation was requested. Restart Windows, then click AutoGMX.bat again to resume." -ForegroundColor Yellow
            } elseif ($status -eq "NEEDS_INITIALIZATION") {
                Write-Host "Open the installed Ubuntu once to finish its first-time setup, then click AutoGMX.bat again." -ForegroundColor Yellow
            } else {
                Write-Host "Installation is not complete. Review the message above and the install report, then click AutoGMX.bat again." -ForegroundColor Red
            }
            $failureCode = 2
            if ($exitCode -ne 0) { $failureCode = $exitCode }
            exit $failureCode
        }
    }

    # A first installation starts under the tiny bootstrap interpreter, which
    # intentionally contains only Python + Tcl/Tk. Refresh the interpreter so
    # the GUI uses the installed environment containing PySide6 and the full
    # scientific dependency set.
    if (Test-AutoGMXInstallIsWsl $RuntimePrefix) {
        if (-not (Test-AutoGMXWindowsGmxProxy $RuntimePrefix)) {
            Write-Host "Creating the Windows gmx command for the installed WSL GROMACS..." -ForegroundColor Cyan
            $proxyCode = Invoke-AutoGMXInstaller $Python @(
                "configure-gmx-command", "--prefix", $RuntimePrefix
            )
            if ($proxyCode -ne 0) {
                Write-Host "AutoGMX can run, but the Windows gmx command could not be configured. Review the installer log." -ForegroundColor Yellow
            } else {
                Write-Host "The gmx command is ready. Open a new PowerShell and run: gmx --version" -ForegroundColor Green
            }
        }
        if ($InstallOnly) {
            Write-Host "AutoGMX and the WSL2 GROMACS environment are installed and verified." -ForegroundColor Green
            exit 0
        }
        # launcher.py reads installed_system=Linux and starts the recorded WSL2
        # distribution; the small Windows bootstrap is sufficient for routing.
        Start-AutoGMXApplication $Python $RuntimePrefix
        exit 0
    }

    $InstalledPython = Get-AutoGMXInstalledPython $RuntimePrefix
    if (-not $InstalledPython) {
        throw "The AutoGMX scientific Python environment is still not runnable after repair. Review runtime\install\install-progress.json and installation-report.html."
    }
    $Python = $InstalledPython
    Add-AutoGMXPythonDllPath $Python

    if ($InstallOnly) {
        Write-Host "AutoGMX and all required environments are installed and verified." -ForegroundColor Green
        exit 0
    }
    Start-AutoGMXApplication $Python $RuntimePrefix
    exit 0
} catch {
    Write-Host "AutoGMX setup failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
