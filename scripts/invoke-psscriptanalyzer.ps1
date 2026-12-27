<#
.SYNOPSIS
Lint the PowerShell resources, harness, and scripts with PSScriptAnalyzer.

.DESCRIPTION
Uses PSScriptAnalyzer from .tools\ in the repository, saving it there first
with Save-PSResource when it is missing, so nothing is installed for the user.
Reports every Warning and Error finding and exits non-zero when there are any.

.PARAMETER AnalyzerVersion
Version range of PSScriptAnalyzer to save and import.

.EXAMPLE
pwsh -NoProfile -File scripts\invoke-psscriptanalyzer.ps1
Lints every .ps1 file under src, tests, and scripts.
#>
#Requires -Version 7.4
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$AnalyzerVersion = '[1.24.0,2.0)'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$PSNativeCommandUseErrorActionPreference = $true

#region Constants
$Root = Split-Path -Parent $PSScriptRoot
$ToolsFolder = Join-Path $Root '.tools'
$SettingsFile = Join-Path $Root 'PSScriptAnalyzerSettings.psd1'
$LintedFolders = 'src', 'tests', 'scripts' | ForEach-Object { Join-Path $Root $_ }
#endregion Constants

#region Helpers
<#
.SYNOPSIS
Return the newest PSScriptAnalyzer manifest under a folder, or nothing.
#>
function Find-AnalyzerManifest {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [Parameter(Mandatory)]
        [ValidateNotNullOrEmpty()]
        [string]$ToolsPath
    )
    Get-ChildItem -Path (Join-Path $ToolsPath 'PSScriptAnalyzer') -Filter 'PSScriptAnalyzer.psd1' -Recurse -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Directory.Name } -Descending |
        Select-Object -First 1 -ExpandProperty FullName
}

<#
.SYNOPSIS
Return the PSScriptAnalyzer manifest under .tools, saving the module there first if needed.
#>
function Get-AnalyzerManifest {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [Parameter(Mandatory)]
        [ValidateNotNullOrEmpty()]
        [string]$ToolsPath,

        [Parameter(Mandatory)]
        [ValidateNotNullOrEmpty()]
        [string]$Version
    )
    $manifest = Find-AnalyzerManifest -ToolsPath $ToolsPath
    if (-not $manifest) {
        New-Item -ItemType Directory -Path $ToolsPath -Force | Out-Null
        Save-PSResource -Name PSScriptAnalyzer -Version $Version -Path $ToolsPath -Repository PSGallery -TrustRepository -Quiet
        $manifest = Find-AnalyzerManifest -ToolsPath $ToolsPath
    }
    if (-not $manifest) {
        throw "Process: Save PSScriptAnalyzer. Error: no PSScriptAnalyzer.psd1 under '$ToolsPath'. Solution: Delete '$ToolsPath' and run again."
    }
    return $manifest
}
#endregion Helpers

#region Main
<#
.SYNOPSIS
Lint every script and fail when there is a finding.
#>
function Main {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [Parameter(Mandatory)]
        [ValidateNotNullOrEmpty()]
        [string]$AnalyzerVersion
    )
    Import-Module -Name (Get-AnalyzerManifest -ToolsPath $ToolsFolder -Version $AnalyzerVersion) -Force

    $files = @(Get-ChildItem -Path $LintedFolders -Filter '*.ps1' -Recurse)
    $findings = @(foreach ($file in $files) {
            Invoke-ScriptAnalyzer -Path $file.FullName -Settings $SettingsFile
        })
    if ($findings.Count -gt 0) {
        $findings | Format-Table -Property Severity, RuleName, ScriptName, Line, Message -AutoSize -Wrap | Out-String -Width 200 | Write-Output
        throw "Process: PSScriptAnalyzer. Error: $($findings.Count) finding(s) in $($files.Count) files. Solution: Fix them or justify a suppression next to the code."
    }
    Write-Output "PSScriptAnalyzer: no findings in $($files.Count) files."
}

Main -AnalyzerVersion $AnalyzerVersion
#endregion Main
