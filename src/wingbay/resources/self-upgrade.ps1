<#
.SYNOPSIS
Upgrade Wingbay once every Wingbay window has closed.

.DESCRIPTION
"wgb self-upgrade" copies this script to a temporary folder and runs it in a
new window, then exits. A running Wingbay holds its launchers open, and uv
cannot replace a launcher in use, so the script waits until no process runs
from the uv tool folder or from a launcher. It never stops one: close each
Wingbay window, or press Ctrl+C to cancel.

It then runs "uv tool upgrade wingbay", checks that each launcher in uv's bin
folder matches the tool's own copy, and repairs them with
"uv tool install wingbay --force" when they do not. It reports the version,
says when the broker needs "wingbay broker install" (it never runs it), and
offers to reopen Wingbay.

.PARAMETER ToolDir
The uv tool folder of Wingbay, such as %APPDATA%\uv\tools\wingbay.

.PARAMETER Uv
The uv executable.

.PARAMETER From
The version that started the upgrade.

.PARAMETER To
The version PyPI offers.

.PARAMETER Launchers
The launchers in uv's bin folder, separated by "|".

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<temp>\self-upgrade.ps1" -ToolDir "<uv tools>\wingbay" -Uv "<path>\uv.exe" -From 0.11.0 -To 0.12.0 -Launchers "<bin>\wgb.exe|<bin>\wingbay.exe"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ToolDir,
    [Parameter(Mandatory)][string]$Uv,
    [Parameter(Mandatory)][string]$From,
    [Parameter(Mandatory)][string]$To,
    [Parameter(Mandatory)][string]$Launchers
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Repair = 'uv tool install wingbay --force'
$Installed = @($Launchers -split '\|' | Where-Object { $_ })
$Host.UI.RawUI.WindowTitle = 'Wingbay Upgrade'

function Get-WingbayProcess {
    <# Processes that run from the tool folder or a launcher, other than this one. #>
    $root = $ToolDir.TrimEnd('\') + '\'
    Get-Process | Where-Object {
        $path = $_.Path
        $_.Id -ne $PID -and $path -and (
            $path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -or
            ($Installed | Where-Object { $_ -ieq $path })
        )
    }
}

function Get-Digest([string]$Path) {
    <#
    The SHA-256 of a file. Not Get-FileHash: when PowerShell 7 started Wingbay, this
    window inherits its PSModulePath, and Windows PowerShell cannot load that command.
    #>
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        [BitConverter]::ToString($sha256.ComputeHash([IO.File]::ReadAllBytes($Path)))
    }
    finally {
        $sha256.Dispose()
    }
}

function Get-LauncherProblem {
    <# Each launcher that is missing or differs from the tool's own copy. #>
    foreach ($launcher in $Installed) {
        $name = Split-Path -Leaf $launcher
        $source = Join-Path (Join-Path $ToolDir 'Scripts') $name
        if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
            "$name is missing from $(Split-Path -Parent $launcher)."
        }
        elseif ((Test-Path -LiteralPath $source -PathType Leaf) -and
            (Get-Digest $launcher) -ne (Get-Digest $source)) {
            "$name in $(Split-Path -Parent $launcher) does not match the tool's copy."
        }
    }
}

function Exit-Upgrade([int]$Code) {
    Write-Host ''
    Read-Host 'Press Enter to close this window' | Out-Null
    exit $Code
}

try {
    Write-Host "Upgrading Wingbay $From to $To."
    $shown = ''
    while ($running = @(Get-WingbayProcess)) {
        $names = ($running | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '
        if ($names -ne $shown) {
            Write-Host "Waiting for Wingbay to close: $names"
            Write-Host 'Close each Wingbay window to continue; nothing is stopped for you. Ctrl+C cancels.'
            $shown = $names
        }
        Start-Sleep -Seconds 1
    }

    Write-Host ''
    & $Uv tool upgrade wingbay
    $upgraded = $LASTEXITCODE -eq 0

    $problems = @(Get-LauncherProblem)
    if ($problems) {
        Write-Host ''
        $problems | ForEach-Object { Write-Host $_ }
        Write-Host "Repairing with: $Repair"
        & $Uv tool install wingbay --force
        $problems = @(Get-LauncherProblem)
    }

    $python = Join-Path (Join-Path $ToolDir 'Scripts') 'python.exe'
    $version = & $python -c "from importlib.metadata import version; print(version('wingbay'))"

    Write-Host ''
    if (-not $upgraded -or $problems) {
        Write-Host "The upgrade did not finish. Wingbay is at $version."
        $problems | ForEach-Object { Write-Host $_ }
        Write-Host "With every Wingbay window closed, run: $Repair"
        Exit-Upgrade 1
    }
    Write-Host "Wingbay is now $version."

    $wgb = $Installed | Select-Object -First 1
    if (-not $wgb) {
        Exit-Upgrade 0
    }
    $broker = (& $wgb broker status) -join ' '
    if ($broker -match 'Hash Mismatch') {
        Write-Host 'The broker changed in this version. To update it, run: wingbay broker install'
    }

    Write-Host ''
    $answer = Read-Host 'Press Enter to open Wingbay, or type n to close this window'
    if ($answer -ne 'n') {
        & $wgb
    }
}
catch {
    Write-Host ''
    Write-Host "The upgrade stopped: $($_.Exception.Message)"
    Write-Host "With every Wingbay window closed, run: $Repair"
    Exit-Upgrade 1
}
