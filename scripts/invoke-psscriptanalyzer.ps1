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
[CmdletBinding()]
param(
    [string]$AnalyzerVersion = '[1.24.0,2.0)'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $root '.tools'
$settings = Join-Path $root 'PSScriptAnalyzerSettings.psd1'

$manifest = Get-ChildItem -Path (Join-Path $tools 'PSScriptAnalyzer') -Filter 'PSScriptAnalyzer.psd1' -Recurse -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($null -eq $manifest) {
    New-Item -ItemType Directory -Path $tools -Force | Out-Null
    Save-PSResource -Name PSScriptAnalyzer -Version $AnalyzerVersion -Path $tools -Repository PSGallery -TrustRepository -Quiet
    $manifest = Get-ChildItem -Path (Join-Path $tools 'PSScriptAnalyzer') -Filter 'PSScriptAnalyzer.psd1' -Recurse | Select-Object -First 1
}
Import-Module -Name $manifest.FullName -Force

$files = Get-ChildItem -Path (Join-Path $root 'src'), (Join-Path $root 'tests'), (Join-Path $root 'scripts') -Filter '*.ps1' -Recurse
$findings = foreach ($file in $files) {
    Invoke-ScriptAnalyzer -Path $file.FullName -Settings $settings
}
$findings | Format-Table -Property Severity, RuleName, ScriptName, Line, Message -AutoSize -Wrap | Out-String -Width 200 | Write-Output
if (@($findings).Count -gt 0) {
    Write-Error "Process: PSScriptAnalyzer. Error: $(@($findings).Count) finding(s) in $($files.Count) files. Solution: Fix them or justify a suppression next to the code."
}
Write-Output "PSScriptAnalyzer: no findings in $($files.Count) files."
