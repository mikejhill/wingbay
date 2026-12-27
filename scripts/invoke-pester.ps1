<#
.SYNOPSIS
Run the Pester tests for broker.ps1 and bridge.ps1.

.DESCRIPTION
Runs every *.Tests.ps1 file under tests\pester with Pester 5 in the current
PowerShell, which should be Windows PowerShell 5.1 (the edition the broker and
bridge run in). Pester is saved once into .tools\ in the repository with
PowerShell 7's Save-PSResource, so nothing is installed for the user and no
package provider is bootstrapped. Writes a JUnit report to reports\pester.xml.

.PARAMETER PesterVersion
Version range of Pester to save and import.

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\invoke-pester.ps1
Runs the suite and exits non-zero when a test fails.

.NOTES
Needs PowerShell 7 on PATH the first time, to save Pester.
#>
#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$PesterVersion = '[5.7.1,6.0)'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

#region Constants
$Root = Split-Path -Parent $PSScriptRoot
$ToolsFolder = Join-Path $Root '.tools'
$ReportsFolder = Join-Path $Root 'reports'
#endregion Constants

#region Helpers
<#
.SYNOPSIS
Return the Pester 5 manifest under .tools, saving Pester there first if needed.
#>
function Get-PesterManifest {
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
    $find = { Get-ChildItem -Path (Join-Path $ToolsPath 'Pester') -Filter 'Pester.psd1' -Recurse -ErrorAction SilentlyContinue |
            Sort-Object { [version]$_.Directory.Name } -Descending | Select-Object -First 1 }
    $manifest = & $find
    if ($null -eq $manifest) {
        $pwsh = Get-Command -Name 'pwsh' -CommandType Application -ErrorAction SilentlyContinue
        if ($null -eq $pwsh) {
            throw "Process: Save Pester. Error: PowerShell 7 (pwsh) is not on PATH. Solution: Install PowerShell 7, or save Pester 5 into '$ToolsPath' by hand."
        }
        New-Item -ItemType Directory -Path $ToolsPath -Force | Out-Null
        $command = "Save-PSResource -Name Pester -Version '$Version' -Path '$ToolsPath' -Repository PSGallery -TrustRepository -Quiet"
        & $pwsh.Source -NoProfile -NonInteractive -Command $command
        if ($LASTEXITCODE -ne 0) {
            throw "Process: Save Pester. Error: Save-PSResource exited with $LASTEXITCODE. Solution: Check network access to the PowerShell Gallery."
        }
        $manifest = & $find
    }
    if ($null -eq $manifest) {
        throw "Process: Save Pester. Error: no Pester.psd1 under '$ToolsPath'. Solution: Delete '$ToolsPath' and run again."
    }
    return $manifest.FullName
}

#endregion Helpers

#region Main
<#
.SYNOPSIS
Run the suite and write its JUnit report.
#>
function Main {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]
        [ValidateNotNullOrEmpty()]
        [string]$PesterVersion
    )
    Import-Module -Name (Get-PesterManifest -ToolsPath $ToolsFolder -Version $PesterVersion) -Force
    New-Item -ItemType Directory -Path $ReportsFolder -Force | Out-Null

    $configuration = New-PesterConfiguration
    $configuration.Run.Path = Join-Path $Root 'tests\pester'
    $configuration.Run.Exit = $true
    $configuration.Output.Verbosity = 'Detailed'
    $configuration.TestResult.Enabled = $true
    $configuration.TestResult.OutputFormat = 'JUnitXml'
    $configuration.TestResult.OutputPath = Join-Path $ReportsFolder 'pester.xml'
    Invoke-Pester -Configuration $configuration
}

Main -PesterVersion $PesterVersion
#endregion Main
