<#
.SYNOPSIS
Install or remove the Wingbay broker in %ProgramFiles%\Wingbay.

.DESCRIPTION
Wingbay runs this script elevated for "wingbay broker install" and
"wingbay broker uninstall", so the UAC prompt shows a readable command line.

Install copies the packaged broker.ps1 to a staging file in
%ProgramFiles%\Wingbay, checks its SHA-256 against the hash Wingbay pins,
and only then moves it into place. The folder lets administrators and
SYSTEM change it and other users only read it. Uninstall removes the folder;
the audit log in %ProgramData%\Wingbay stays.

Install also corrects the capitals of both folder names when an earlier
version created them with others (ADR-0026). Their contents stay.

The target folder comes from the system, never from an argument.

.PARAMETER Action
Install or Uninstall.

.PARAMETER Source
Install only: the packaged broker.ps1 to copy.

.PARAMETER Sha256
Install only: the lowercase SHA-256 the copied broker must have.

.EXAMPLE
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "<package>\resources\install-broker.ps1" -Action Install -Source "<package>\resources\broker.ps1" -Sha256 <64 hex digits>
Started by Wingbay through ShellExecuteEx with the runas verb.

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
Renames a folder in one step, built in memory (nothing compiled to disk).

.DESCRIPTION
Directory.Move refuses a rename that changes only capitals, and going through a
temporary name would leave a moment in which any user could create the
%ProgramData% folder. MoveFileW does it in one step.
#>
class FolderRename {
    static [type]$Type = $null

    <#
    .SYNOPSIS
    Return the in-memory P/Invoke type, creating it once.
    #>
    static [type] Get() {
        if ($null -ne [FolderRename]::Type) { return [FolderRename]::Type }
        $assembly = [System.AppDomain]::CurrentDomain.DefineDynamicAssembly(
            [System.Reflection.AssemblyName]::new('WingbaySetupNative'),
            [System.Reflection.Emit.AssemblyBuilderAccess]::Run)
        $module = $assembly.DefineDynamicModule('WingbaySetupNative')
        $builder = $module.DefineType('WingbaySetupNative.Kernel32', 'Public, Class, Sealed')
        $pinvoke = $builder.DefinePInvokeMethod(
            'MoveFileW', 'kernel32.dll',
            [System.Reflection.MethodAttributes]'Public, Static, PinvokeImpl, HideBySig',
            [System.Reflection.CallingConventions]::Standard,
            [bool], [type[]]@([string], [string]),
            [System.Runtime.InteropServices.CallingConvention]::Winapi,
            [System.Runtime.InteropServices.CharSet]::Unicode)
        # Without PreserveSig the BOOL return is read as an HRESULT and lost.
        $pinvoke.SetImplementationFlags([System.Reflection.MethodImplAttributes]::PreserveSig)
        [FolderRename]::Type = $builder.CreateType()
        return [FolderRename]::Type
    }

    <#
    .SYNOPSIS
    Rename a folder; return false when Windows refuses.
    #>
    static [bool] Move([string]$from, [string]$to) {
        return [FolderRename]::Get()::MoveFileW($from, $to)
    }
}

<#
.SYNOPSIS
Fixed facts for installing the broker.
#>
class BrokerSetup {
    static [string]$HomeName = 'Wingbay'
    static [string]$ScriptName = 'broker.ps1'
    # Administrators and SYSTEM: full control; Users: read and execute; not inherited from above.
    static [string]$FolderSddl = 'D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)'
    static [string]$HashPattern = '\A[0-9a-f]{64}\z'
    static [int]$ExitOk = 0
    static [int]$ExitHashMismatch = 2
    static [int]$ExitInvalid = 3

    <#
    .SYNOPSIS
    %ProgramFiles%\Wingbay, from the system.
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
    Give an existing folder exactly this spelling; return whether it has it now.

    .DESCRIPTION
    Windows finds the folder under any capitals, so a failure (a program holds
    the folder open) changes nothing that matters and the next install tries again.
    #>
    static [bool] Respell([string]$parent, [string]$name) {
        try {
            foreach ($path in [System.IO.Directory]::GetDirectories($parent, $name)) {
                if ([System.IO.Path]::GetFileName($path) -ceq $name) { return $true }
                return [FolderRename]::Move($path, [System.IO.Path]::Combine($parent, $name))
            }
        } catch {
            [System.Console]::Error.WriteLine("Folder name not changed: $($_.Exception.Message)")
        }
        return $false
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
    if (-not $PSCmdlet.ShouldProcess($root, "$Action the Wingbay broker")) { exit [BrokerSetup]::ExitOk }
    if ($Action -eq 'Install') {
        $code = [BrokerSetup]::Install($Source, $Sha256, $root, [BrokerSetup]::FolderSddl)
        if ($code -eq [BrokerSetup]::ExitOk) {
            foreach ($folder in 'ProgramFiles', 'CommonApplicationData') {
                [void][BrokerSetup]::Respell([System.Environment]::GetFolderPath($folder), [BrokerSetup]::HomeName)
            }
        }
        exit $code
    }
    exit [BrokerSetup]::Uninstall($root)
}
