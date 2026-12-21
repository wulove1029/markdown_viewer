<#
.SYNOPSIS
    Verify packaged Markdown Viewer Watchdog scenarios on Windows.

.DESCRIPTION
    Covers the four packaged Watchdog cases that CHANGELOG.md still lists as
    untested: a clean Windows machine without Python, changing the Watchdog
    port in a packaged build, admin install/upgrade/uninstall, and SSH remote
    monitoring.

    Writes structured JSON and Markdown reports to -ReportDir.

.PARAMETER Installer
    Path to the current MarkdownViewer_Setup_vX.Y.Z.exe.

.PARAMETER OldInstaller
    Optional previous installer used by the upgrade scenario.

.PARAMETER Scenario
    clean | port | install | ssh | all

.PARAMETER ReportDir
    Directory that receives report.json and report.md.

.PARAMETER AiwatchHome
    Isolated Watchdog data directory (sets AIWATCH_HOME). Defaults to a
    folder under ReportDir so the user's ~/.aiwatch is left alone.

.PARAMETER InstallDir
    Installation folder. Defaults to a folder under ReportDir.

.PARAMETER SshHost
    Optional SSH host alias for the ssh scenario. When omitted, the script
    looks for remotes.json in AiwatchHome.

.PARAMETER Port
    Alternate Watchdog port used by the port scenario. Default 18787.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\verify_packaged_watchdog.ps1 `
        -Installer installer_output\MarkdownViewer_Setup_v1.40.0.exe `
        -Scenario all -ReportDir tmp\watchdog-verify
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Installer,

    [string]$OldInstaller = "",

    [ValidateSet("clean", "port", "install", "ssh", "all")]
    [string]$Scenario = "all",

    [string]$ReportDir = "",

    [string]$AiwatchHome = "",

    [string]$InstallDir = "",

    [string]$SshHost = "",

    [int]$Port = 18787
)

$ErrorActionPreference = "Stop"
$DefaultWatchdogPort = 8787

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-Utf8File {
    param([string]$Path, [string]$Text)
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function New-Check {
    param(
        [string]$Name,
        [string]$Status,
        [string]$Detail
    )
    return [ordered]@{
        name   = $Name
        status = $Status
        detail = $Detail
    }
}

function Get-PythonCommands {
    $found = @()
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $found += $cmd.Source }
    }
    return $found
}

function Invoke-SilentSetup {
    param([string]$SetupPath, [string]$TargetDir)
    $args = @(
        "/VERYSILENT",
        "/NORESTART",
        "/SUPPRESSMSGBOXES",
        "/DIR=`"$TargetDir`""
    )
    $proc = Start-Process -FilePath $SetupPath -ArgumentList $args -Wait -PassThru
    return $proc.ExitCode
}

function Get-Uninstaller {
    param([string]$TargetDir)
    $candidates = @(
        (Join-Path $TargetDir "unins000.exe"),
        (Join-Path $TargetDir "unins001.exe")
    )
    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) { return $path }
    }
    return $null
}

function Invoke-SilentUninstall {
    param([string]$TargetDir)
    $uninstaller = Get-Uninstaller -TargetDir $TargetDir
    if (-not $uninstaller) { return 1 }
    $proc = Start-Process -FilePath $uninstaller -ArgumentList @("/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES") -Wait -PassThru
    return $proc.ExitCode
}

function Get-InstalledExe {
    param([string]$TargetDir)
    return Join-Path $TargetDir "MarkdownViewer.exe"
}

function Wait-WatchdogStatus {
    param([int]$ListenPort, [int]$TimeoutSec = 25)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $url = "http://127.0.0.1:$ListenPort/api/status"
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -eq 200) {
                return $response.Content
            }
        } catch {
            Start-Sleep -Milliseconds 400
        }
    }
    return $null
}

function Start-BundledWatchdog {
    param([string]$ExePath, [string]$HomeDir)
    $env:AIWATCH_HOME = $HomeDir
    $proc = Start-Process -FilePath $ExePath -ArgumentList @("--agent-watchdog", "--serve", "--background") -PassThru -WindowStyle Hidden
    return $proc
}

function Stop-BundledWatchdog {
    param([string]$ExePath)
    if (-not (Test-Path -LiteralPath $ExePath)) { return }
    Start-Process -FilePath $ExePath -ArgumentList @("--agent-watchdog-stop") -Wait -WindowStyle Hidden | Out-Null
}

function Read-RememberedPort {
    param([string]$HomeDir)
    $settings = Join-Path $HomeDir "settings.json"
    if (-not (Test-Path -LiteralPath $settings)) { return $null }
    try {
        $data = Get-Content -LiteralPath $settings -Raw -Encoding UTF8 | ConvertFrom-Json
        return [int]$data.port
    } catch {
        return $null
    }
}

if ($env:OS -notlike "*Windows*") {
    Write-Error "verify_packaged_watchdog.ps1 must run on Windows."
    exit 2
}

$Installer = (Resolve-Path -LiteralPath $Installer).Path
if (-not $ReportDir) {
    $ReportDir = Join-Path (Get-Location) "watchdog-verify-report"
}
New-Item -ItemType Directory -Force -Path $ReportDir | Out-Null
$ReportDir = (Resolve-Path -LiteralPath $ReportDir).Path

if (-not $AiwatchHome) {
    $AiwatchHome = Join-Path $ReportDir "aiwatch-home"
}
New-Item -ItemType Directory -Force -Path $AiwatchHome | Out-Null
$AiwatchHome = (Resolve-Path -LiteralPath $AiwatchHome).Path

if (-not $InstallDir) {
    $InstallDir = Join-Path $ReportDir "install"
}
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

$wanted = @()
if ($Scenario -eq "all") {
    $wanted = @("clean", "port", "install", "ssh")
} else {
    $wanted = @($Scenario)
}

$results = @()
$exe = Get-InstalledExe -TargetDir $InstallDir
$isAdmin = Test-IsAdministrator

foreach ($name in $wanted) {
    $checks = @()
    $status = "passed"

    try {
        if ($name -eq "clean") {
            $pythons = @(Get-PythonCommands)
            if ($pythons.Count -eq 0) {
                $checks += New-Check "python-absent" "passed" "No py/python/python3 on PATH."
            } else {
                $checks += New-Check "python-absent" "warning" ("Python is on PATH: " + ($pythons -join ", ") + ". Re-run in Windows Sandbox for a clean machine.")
            }

            if (-not $isAdmin) {
                $checks += New-Check "admin" "failed" "Silent install requires an elevated PowerShell."
                $status = "failed"
            } else {
                $code = Invoke-SilentSetup -SetupPath $Installer -TargetDir $InstallDir
                if ($code -eq 0 -and (Test-Path -LiteralPath $exe)) {
                    $checks += New-Check "silent-install" "passed" "Installed to $InstallDir"
                } else {
                    $checks += New-Check "silent-install" "failed" "Installer exit code $code"
                    $status = "failed"
                }
            }

            $bundle = Join-Path $InstallDir "_internal\agent_watchdog\aiwatch.py"
            if (Test-Path -LiteralPath $bundle) {
                $checks += New-Check "bundled-aiwatch" "passed" $bundle
            } else {
                $checks += New-Check "bundled-aiwatch" "failed" "Bundled aiwatch.py is missing."
                $status = "failed"
            }

            if ((Test-Path -LiteralPath $exe) -and $status -ne "failed") {
                Start-BundledWatchdog -ExePath $exe -HomeDir $AiwatchHome | Out-Null
                $body = Wait-WatchdogStatus -ListenPort $DefaultWatchdogPort
                if ($body) {
                    $checks += New-Check "watchdog-http" "passed" "Packaged --agent-watchdog answered /api/status on $DefaultWatchdogPort without system Python."
                } else {
                    $checks += New-Check "watchdog-http" "failed" "Watchdog did not answer on port $DefaultWatchdogPort."
                    $status = "failed"
                }
                Stop-BundledWatchdog -ExePath $exe
            }
        }
        elseif ($name -eq "port") {
            if (-not (Test-Path -LiteralPath $exe)) {
                if (-not $isAdmin) {
                    $checks += New-Check "admin" "failed" "Need admin to install before the port scenario."
                    $status = "failed"
                } else {
                    $null = Invoke-SilentSetup -SetupPath $Installer -TargetDir $InstallDir
                }
            }
            if (Test-Path -LiteralPath $exe) {
                Start-BundledWatchdog -ExePath $exe -HomeDir $AiwatchHome | Out-Null
                $null = Wait-WatchdogStatus -ListenPort $DefaultWatchdogPort
                $env:AIWATCH_HOME = $AiwatchHome
                $set = Start-Process -FilePath $exe -ArgumentList @("--agent-watchdog", "--set-port", "$Port") -Wait -PassThru -WindowStyle Hidden
                $remembered = Read-RememberedPort -HomeDir $AiwatchHome
                if ($set.ExitCode -eq 0 -and $remembered -eq $Port) {
                    $checks += New-Check "set-port-exit" "passed" "Exit 0 and settings.json port=$Port"
                } else {
                    $checks += New-Check "set-port-exit" "failed" "Exit $($set.ExitCode), remembered port $remembered"
                    $status = "failed"
                }
                $moved = Wait-WatchdogStatus -ListenPort $Port
                if ($moved) {
                    $checks += New-Check "new-port-http" "passed" "Watchdog answered on $Port"
                } else {
                    $checks += New-Check "new-port-http" "failed" "Watchdog did not answer on $Port"
                    $status = "failed"
                }
                Stop-BundledWatchdog -ExePath $exe
            } else {
                $checks += New-Check "installed-exe" "failed" "MarkdownViewer.exe is not installed."
                $status = "failed"
            }
        }
        elseif ($name -eq "install") {
            if (-not $isAdmin) {
                $checks += New-Check "admin" "failed" "Install/upgrade/uninstall must run elevated."
                $status = "failed"
            } else {
                if ($OldInstaller) {
                    $OldInstaller = (Resolve-Path -LiteralPath $OldInstaller).Path
                    $oldCode = Invoke-SilentSetup -SetupPath $OldInstaller -TargetDir $InstallDir
                    if ($oldCode -eq 0) {
                        $checks += New-Check "install-old" "passed" "Old installer exit 0"
                    } else {
                        $checks += New-Check "install-old" "failed" "Old installer exit $oldCode"
                        $status = "failed"
                    }
                } else {
                    $checks += New-Check "install-old" "skipped" "No -OldInstaller supplied; upgrade starts from a fresh install of the current build."
                }

                if (Test-Path -LiteralPath $exe) {
                    Start-BundledWatchdog -ExePath $exe -HomeDir $AiwatchHome | Out-Null
                    $null = Wait-WatchdogStatus -ListenPort $DefaultWatchdogPort
                }

                $upgradeCode = Invoke-SilentSetup -SetupPath $Installer -TargetDir $InstallDir
                if ($upgradeCode -eq 0 -and (Test-Path -LiteralPath $exe)) {
                    $checks += New-Check "upgrade" "passed" "Current installer exit 0"
                } else {
                    $checks += New-Check "upgrade" "failed" "Current installer exit $upgradeCode"
                    $status = "failed"
                }

                $uninstallCode = Invoke-SilentUninstall -TargetDir $InstallDir
                Start-Sleep -Seconds 2
                if ($uninstallCode -eq 0 -and -not (Test-Path -LiteralPath $exe)) {
                    $checks += New-Check "uninstall" "passed" "Uninstaller removed MarkdownViewer.exe"
                } else {
                    $checks += New-Check "uninstall" "failed" "Uninstall exit $uninstallCode; exe still present: $(Test-Path -LiteralPath $exe)"
                    $status = "failed"
                }

                if (Test-Path -LiteralPath $AiwatchHome) {
                    $checks += New-Check "aiwatch-home-kept" "passed" "Uninstall left AIWATCH_HOME in place."
                }
            }
        }
        elseif ($name -eq "ssh") {
            $ssh = Get-Command ssh -ErrorAction SilentlyContinue
            if ($ssh) {
                $checks += New-Check "ssh-client" "passed" $ssh.Source
            } else {
                $checks += New-Check "ssh-client" "failed" "OpenSSH client (ssh.exe) is not on PATH."
                $status = "failed"
            }

            $remotesFile = Join-Path $AiwatchHome "remotes.json"
            if ($SshHost) {
                $payload = ConvertTo-Json @(@{ host = $SshHost; name = $SshHost })
                Write-Utf8File -Path $remotesFile -Text $payload
                $checks += New-Check "remotes-json" "passed" "Wrote remotes.json for $SshHost"
            } elseif (Test-Path -LiteralPath $remotesFile) {
                $checks += New-Check "remotes-json" "passed" "Using existing $remotesFile"
            } else {
                $checks += New-Check "remotes-json" "skipped" "No -SshHost and no remotes.json; SSH monitoring cannot be exercised."
                if ($status -eq "passed") { $status = "skipped" }
            }

            if ((Test-Path -LiteralPath $remotesFile) -and $ssh) {
                if (-not (Test-Path -LiteralPath $exe)) {
                    if ($isAdmin) {
                        $null = Invoke-SilentSetup -SetupPath $Installer -TargetDir $InstallDir
                    }
                }
                if (Test-Path -LiteralPath $exe) {
                    Start-BundledWatchdog -ExePath $exe -HomeDir $AiwatchHome | Out-Null
                    $body = Wait-WatchdogStatus -ListenPort $DefaultWatchdogPort -TimeoutSec 40
                    if ($body) {
                        $parsed = $body | ConvertFrom-Json
                        $remoteErrors = @()
                        if ($parsed.remote_errors) { $remoteErrors = @($parsed.remote_errors) }
                        if ($remoteErrors.Count -eq 0) {
                            $checks += New-Check "remote-poll" "passed" "Watchdog answered /api/status with remotes configured and no remote_errors."
                        } else {
                            $checks += New-Check "remote-poll" "failed" ($remoteErrors -join "; ")
                            $status = "failed"
                        }
                    } else {
                        $checks += New-Check "remote-poll" "failed" "Watchdog did not answer while remotes.json was present."
                        $status = "failed"
                    }
                    Stop-BundledWatchdog -ExePath $exe
                } else {
                    $checks += New-Check "installed-exe" "failed" "Need an installed packaged build for the SSH scenario."
                    $status = "failed"
                }
            }
        }
    } catch {
        $checks += New-Check "exception" "failed" $_.Exception.Message
        $status = "failed"
    }

    if ($status -eq "passed") {
        foreach ($check in $checks) {
            if ($check.status -eq "failed") { $status = "failed" }
        }
    }

    $results += [ordered]@{
        scenario = $name
        status   = $status
        checks   = $checks
    }
}

$failed = @($results | Where-Object { $_.status -eq "failed" }).Count
$report = [ordered]@{
    generated_at = (Get-Date).ToString("s")
    installer    = $Installer
    old_installer = $OldInstaller
    scenario     = $Scenario
    install_dir  = $InstallDir
    aiwatch_home = $AiwatchHome
    admin        = $isAdmin
    failed       = $failed
    results      = $results
}

$jsonPath = Join-Path $ReportDir "report.json"
$mdPath = Join-Path $ReportDir "report.md"
Write-Utf8File -Path $jsonPath -Text ($report | ConvertTo-Json -Depth 8)

$md = @()
$md += "# Packaged Watchdog verification"
$md += ""
$md += "- Installer: ``$Installer``"
$md += "- Scenario: ``$Scenario``"
$md += "- Admin: $isAdmin"
$md += "- Failed scenarios: $failed"
$md += ""
foreach ($item in $results) {
    $md += "## $($item.scenario) — $($item.status)"
    $md += ""
    foreach ($check in $item.checks) {
        $md += "- **$($check.name)** [$($check.status)]: $($check.detail)"
    }
    $md += ""
}
Write-Utf8File -Path $mdPath -Text (($md -join "`n") + "`n")

Write-Host "Wrote $jsonPath"
Write-Host "Wrote $mdPath"
if ($failed -gt 0) { exit 1 }
exit 0
