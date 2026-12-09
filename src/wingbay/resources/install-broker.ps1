<#
.SYNOPSIS
Install or remove the WinGBay broker in %ProgramFiles%\WinGBay.

.DESCRIPTION
WinGBay runs this script elevated for "wingbay broker install" and
"wingbay broker uninstall", so the UAC prompt shows a readable command line.

Install copies the packaged broker.ps1 to a staging file in
%ProgramFiles%\WinGBay, checks its SHA-256 against the hash WinGBay pins,
and only then moves it into place. The folder lets administrators and
SYSTEM change it and other users only read it. Uninstall removes the folder;
the audit log in %ProgramData%\WinGBay stays.

The target folder comes from the system, never from an argument.

.PARAMETER Action
Install or Uninstall.

.PARAMETER Source
Install only: the packaged broker.ps1 to copy.

.PARAMETER Sha256
Install only: the lowercase SHA-256 the copied broker must have.

.EXAMPLE
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "<package>\resources\install-broker.ps1" -Action Install -Source "<package>\resources\broker.ps1" -Sha256 <64 hex digits>
Started by WinGBay through ShellExecuteEx with the runas verb.

.NOTES
Exit codes: 0 done, 2 hash mismatch (nothing installed), 3 invalid arguments.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Install', 'Uninstall')]
    [string]$Action,

    [string]$Source,

    [string]$Sha256
)

$PSModuleAutoloadingPreference = 'None'
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Fixed facts for installing the broker.
#>
class BrokerSetup {
    static [string]$HomeName = 'WinGBay'
    static [string]$ScriptName = 'broker.ps1'
    # Administrators and SYSTEM: full control; Users: read and execute; not inherited from above.
    static [string]$FolderSddl = 'D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)'
    static [string]$HashPattern = '\A[0-9a-f]{64}\z'
    static [int]$ExitOk = 0
    static [int]$ExitHashMismatch = 2
    static [int]$ExitInvalid = 3

    <#
    .SYNOPSIS
    %ProgramFiles%\WinGBay, from the system.
    #>
    static [string] HomeFolder() {
        return [System.IO.Path]::Combine([System.Environment]::GetFolderPath('ProgramFiles'), [BrokerSetup]::HomeName)
    }

    <#
    .SYNOPSIS
    The lowercase hex SHA-256 of a file.
    #>
    static [string] FileSha256([string]$path) {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        [byte[]]$bytes = @()
        $stream = [System.IO.File]::OpenRead($path)
        try {
            $bytes = $sha.ComputeHash($stream)
        } finally {
            $stream.Dispose()
            $sha.Dispose()
        }
        return [System.BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    }

    <#
    .SYNOPSIS
    Copy, verify, and move the broker into place under a folder with the given DACL; return the exit code.
    #>
    static [int] Install([string]$source, [string]$sha256, [string]$root, [string]$sddl) {
        if (-not [regex]::IsMatch([string]$sha256, [BrokerSetup]::HashPattern) -or
            -not [System.IO.File]::Exists($source)) {
            return [BrokerSetup]::ExitInvalid
        }
        $target = [System.IO.Path]::Combine($root, [BrokerSetup]::ScriptName)
        $staged = $target + '.new'
        [void][System.IO.Directory]::CreateDirectory($root)
        $acl = [System.Security.AccessControl.DirectorySecurity]::new()
        $acl.SetSecurityDescriptorSddlForm($sddl, [System.Security.AccessControl.AccessControlSections]::Access)
        [System.IO.Directory]::SetAccessControl($root, $acl)
        [System.IO.File]::Copy($source, $staged, $true)
        if ([BrokerSetup]::FileSha256($staged) -cne $sha256) {
            [System.IO.File]::Delete($staged)
            return [BrokerSetup]::ExitHashMismatch
        }
        if ([System.IO.File]::Exists($target)) { [System.IO.File]::Delete($target) }
        [System.IO.File]::Move($staged, $target)
        return [BrokerSetup]::ExitOk
    }

    <#
    .SYNOPSIS
    Remove the broker folder; return the exit code.
    #>
    static [int] Uninstall([string]$root) {
        if ([System.IO.Directory]::Exists($root)) {
            [System.IO.Directory]::Delete($root, $true)
        }
        return [BrokerSetup]::ExitOk
    }
}

# Dot-sourcing (tests) defines the class without changing anything.
if ($MyInvocation.InvocationName -ne '.') {
    $root = [BrokerSetup]::HomeFolder()
    if (-not $PSCmdlet.ShouldProcess($root, "$Action the WinGBay broker")) { exit [BrokerSetup]::ExitOk }
    if ($Action -eq 'Install') {
        exit [BrokerSetup]::Install($Source, $Sha256, $root, [BrokerSetup]::FolderSddl)
    }
    exit [BrokerSetup]::Uninstall($root)
}
