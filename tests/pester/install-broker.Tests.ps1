<#
.SYNOPSIS
Pester tests for install-broker.ps1: copy, hash check, and removal in a test folder.
#>

[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', '',
    Justification = 'Pester shares variables across BeforeAll, BeforeEach, and It blocks.')]
param()

BeforeAll {
    $repository = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    # Dot-sourcing defines the class; the script changes nothing when dot-sourced.
    . (Join-Path $repository 'src\wingbay\resources\install-broker.ps1') -Action Install
}

Describe 'BrokerSetup' {
    BeforeEach {
        $script:Root = Join-Path $TestDrive ([System.Guid]::NewGuid().ToString('N'))
        $script:Source = Join-Path $TestDrive 'broker.ps1'
        [System.IO.File]::WriteAllText($script:Source, "Write-Output 'broker'`n")
        $script:Hash = [BrokerSetup]::FileSha256($script:Source)
        $script:Target = Join-Path $script:Root 'broker.ps1'
        # The real DACL lets only administrators write; tests run unelevated, so they own the folder.
        $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $script:Sddl = "D:PAI(A;OICI;FA;;;$sid)"
    }

    It 'installs the broker when its hash matches' {
        [BrokerSetup]::Install($script:Source, $script:Hash, $script:Root, $script:Sddl) | Should -Be 0
        [System.IO.File]::ReadAllText($script:Target) | Should -Be "Write-Output 'broker'`n"
        Test-Path -LiteralPath ($script:Target + '.new') | Should -BeFalse
    }

    It 'replaces an older broker' {
        [void][System.IO.Directory]::CreateDirectory($script:Root)
        [System.IO.File]::WriteAllText($script:Target, 'old')
        [BrokerSetup]::Install($script:Source, $script:Hash, $script:Root, $script:Sddl) | Should -Be 0
        [BrokerSetup]::FileSha256($script:Target) | Should -Be $script:Hash
    }

    It 'installs nothing when the hash does not match' {
        [BrokerSetup]::Install($script:Source, ('0' * 64), $script:Root, $script:Sddl) | Should -Be 2
        Test-Path -LiteralPath $script:Target | Should -BeFalse
        Test-Path -LiteralPath ($script:Target + '.new') | Should -BeFalse
    }

    It 'refuses a malformed hash or a missing source' {
        [BrokerSetup]::Install($script:Source, $script:Hash.ToUpperInvariant(), $script:Root, $script:Sddl) | Should -Be 3
        [BrokerSetup]::Install((Join-Path $TestDrive 'absent.ps1'), $script:Hash, $script:Root, $script:Sddl) | Should -Be 3
        Test-Path -LiteralPath $script:Root | Should -BeFalse
    }

    It 'removes the broker folder and tolerates a missing one' {
        [BrokerSetup]::Install($script:Source, $script:Hash, $script:Root, $script:Sddl) | Should -Be 0
        [BrokerSetup]::Uninstall($script:Root) | Should -Be 0
        Test-Path -LiteralPath $script:Root | Should -BeFalse
        [BrokerSetup]::Uninstall($script:Root) | Should -Be 0
    }

    It 'targets Program Files from the system' {
        [BrokerSetup]::HomeFolder() | Should -Be (Join-Path ([System.Environment]::GetFolderPath('ProgramFiles')) 'WinGBay')
    }
}

Describe 'BrokerSetup folder access' {
    It 'lets only administrators and SYSTEM change the broker folder' {
        [BrokerSetup]::FolderSddl | Should -BeExactly 'D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)'
    }
}
