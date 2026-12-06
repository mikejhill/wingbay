<#
.SYNOPSIS
Pester tests for bridge.ps1 helpers and its request loop without a WinGet module.
#>

[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', '',
    Justification = 'Pester shares variables across BeforeAll, BeforeEach, and It blocks.')]
param()

BeforeAll {
    $repository = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $script:BridgePath = Join-Path $repository 'src\wingbay\resources\bridge.ps1'
    # Dot-sourcing defines the functions; the bridge skips its request loop when dot-sourced.
    . $script:BridgePath

    <#
    .SYNOPSIS
    Run the bridge as WinGBay does, feed it request lines, and return the parsed responses.
    #>
    function Invoke-BridgeProcess {
        param(
            [string[]]$Requests,
            [string]$ModulePath
        )
        $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $start = [System.Diagnostics.ProcessStartInfo]::new($powershell)
        $start.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script:BridgePath`" -ModulePath `"$ModulePath`""
        $start.UseShellExecute = $false
        $start.RedirectStandardInput = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $start.CreateNoWindow = $true
        $process = [System.Diagnostics.Process]::Start($start)
        try {
            foreach ($request in $Requests) { $process.StandardInput.WriteLine($request) }
            $process.StandardInput.Close()
            $output = $process.StandardOutput.ReadToEnd()
            if (-not $process.WaitForExit(60000)) { throw 'bridge did not exit' }
        } finally {
            if (-not $process.HasExited) { $process.Kill() }
            $process.Dispose()
        }
        return @($output -split "`r?`n" | Where-Object { $_ } | ForEach-Object { ConvertFrom-Json -InputObject $_ })
    }
}

Describe 'ConvertTo-BridgeText' {
    It 'returns null for <Case>' -ForEach @(
        @{ Case = 'null'; Value = $null }
        @{ Case = 'an empty string'; Value = '' }
    ) {
        ConvertTo-BridgeText -Value $Value | Should -BeNullOrEmpty
    }

    It 'returns text for a value' {
        ConvertTo-BridgeText -Value 42 | Should -BeExactly '42'
    }
}

Describe 'Get-InstallerScopeOrder' {
    It 'keeps the installed <Scope> scope for an upgrade but accepts scope-less manifests' -ForEach @(
        @{ Scope = 'System' }
        @{ Scope = 'User' }
    ) {
        Get-InstallerScopeOrder -Action 'upgrade' -InstalledScope $Scope |
            Should -Be @($Scope, "$($Scope)OrUnknown")
    }

    It 'never falls back to Any for an upgrade with a known installed scope' {
        Get-InstallerScopeOrder -Action 'upgrade' -InstalledScope 'System' | Should -Not -Contain 'Any'
    }

    It 'accepts any scope for <Case>' -ForEach @(
        @{ Case = 'an install'; Action = 'install'; Installed = $null }
        @{ Case = 'an upgrade with an unknown installed scope'; Action = 'upgrade'; Installed = 'Unknown' }
        @{ Case = 'an upgrade with no installed scope'; Action = 'upgrade'; Installed = $null }
    ) {
        Get-InstallerScopeOrder -Action $Action -InstalledScope $Installed | Should -Be @('Any')
    }
}

Describe 'ConvertTo-RunScope' {
    It 'maps an upgrade at <Scope> scope to <Expected>' -ForEach @(
        @{ Scope = 'machine'; Expected = 'SystemOrUnknown' }
        @{ Scope = 'user'; Expected = 'UserOrUnknown' }
    ) {
        ConvertTo-RunScope -Action 'upgrade' -Scope $Scope | Should -Be $Expected
    }

    It 'keeps an install at <Scope> scope strict as <Expected>' -ForEach @(
        @{ Scope = 'machine'; Expected = 'System' }
        @{ Scope = 'user'; Expected = 'User' }
    ) {
        ConvertTo-RunScope -Action 'install' -Scope $Scope | Should -Be $Expected
    }

    It 'returns null when no scope was given' {
        ConvertTo-RunScope -Action 'upgrade' -Scope $null | Should -BeNullOrEmpty
        ConvertTo-RunScope -Action 'upgrade' -Scope '' | Should -BeNullOrEmpty
    }
}

Describe 'Find-WinGetModule' {
    It 'returns an explicit path that exists' {
        $manifest = Join-Path $TestDrive 'Microsoft.WinGet.Client.psd1'
        Set-Content -LiteralPath $manifest -Value '@{}'
        Find-WinGetModule -Path $manifest | Should -BeExactly $manifest
    }

    It 'names the setting to fix when the explicit path is missing' {
        { Find-WinGetModule -Path (Join-Path $TestDrive 'missing.psd1') } | Should -Throw '*bridge.modulePath*'
    }
}

Describe 'Request loop without a module' {
    BeforeAll {
        $missing = Join-Path $TestDrive 'missing.psd1'
        $script:Responses = Invoke-BridgeProcess -ModulePath $missing -Requests @(
            '{"id":1,"op":"hello"}',
            '{"id":2,"op":"list"}',
            'not json',
            '{"id":4,"op":"quit"}',
            '{"id":5,"op":"hello"}'
        )
    }

    It 'answers hello with the protocol and the start error' {
        $hello = $script:Responses[0]
        $hello.id | Should -Be 1
        $hello.ok | Should -BeTrue
        $hello.result.protocol | Should -Be 1
        $hello.result.module | Should -BeNullOrEmpty
        $hello.result.error | Should -BeLike '*does not exist*'
    }

    It 'fails other requests with the start error' {
        $script:Responses[1].ok | Should -BeFalse
        $script:Responses[1].error | Should -BeLike '*does not exist*'
    }

    It 'answers a malformed line with an error and keeps going' {
        $script:Responses[2].ok | Should -BeFalse
        $script:Responses[2].id | Should -BeNullOrEmpty
    }

    It 'stops reading after quit' {
        $script:Responses.Count | Should -Be 4
        $script:Responses[3].id | Should -Be 4
        $script:Responses[3].ok | Should -BeTrue
    }
}
