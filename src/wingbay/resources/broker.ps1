<#
.SYNOPSIS
Wingbay elevated broker: runs the admin items of one confirmed plan, then exits.

.DESCRIPTION
Started elevated by Wingbay with one UAC prompt. The broker never listens for
connections: it dials the named pipe its parent created, verifies that the
pipe server is its real parent in the same user session, sends a hello with
its own SHA-256, receives one plan, validates every field, freezes it, and
runs each frozen item at most once with an argument list it builds itself.

It can only run "winget install | upgrade | uninstall --exact --id <id>" for
packages from allowlisted sources. It loads no PowerShell modules, reads no
profile, and uses only .NET Framework and Windows Runtime types.

It exits when every frozen item has run, when the pipe closes, when the
parent exits, or when no plan arrives within 120 seconds. If the pipe closes
while winget runs, the broker ends that winget.exe first, never an installer
it started.

.PARAMETER Pipe
Name of the pipe the parent created: wingbay- followed by 32 hex digits.

.PARAMETER ParentPid
Process id of the Wingbay process that launched the broker.

.EXAMPLE
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Program Files\Wingbay\broker.ps1" -Pipe wingbay-0123456789abcdef0123456789abcdef -ParentPid 4242
Started by Wingbay through ShellExecuteEx with the runas verb.

.NOTES
Install it with "wingbay broker install"; it must live in
%ProgramFiles%\Wingbay\, which only administrators can change. -WhatIf
validates everything and reports each command without running it.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidatePattern('\Awingbay-[0-9a-f]{32}\z')]
    [string]$Pipe,

    [ValidateRange(1, 2147483647)]
    [int]$ParentPid
)

# Before anything else: no module may load implicitly from PSModulePath.
$PSModuleAutoloadingPreference = 'None'
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

#region Classes
<#
.SYNOPSIS
Raised when a plan, message, or environment check breaks a broker rule.
#>
class BrokerRefusal : System.Exception {
    BrokerRefusal([string]$message) : base($message) {}
}

<#
.SYNOPSIS
Raised after the broker ended winget because the parent closed the pipe.
#>
class BrokerStopped : System.Exception {
    BrokerStopped([string]$message) : base($message) {}
}

<#
.SYNOPSIS
The broker's fixed rules. Mirrors wingbay.elevation.protocol.
#>
class BrokerRules {
    static [int]$ProtocolVersion = 3
    # Process exit codes the launcher reads.
    static [int]$ExitOk = 0
    static [int]$ExitRefused = 3
    static [int]$ExitFailed = 4
    # The parent closed the pipe while winget ran, and the broker ended that winget.
    static [int]$ExitStopped = 5
    static [string]$IdPattern = '\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}\z'
    static [string]$VersionPattern = '\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}\z'
    static [string]$SourcePattern = '\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z'
    static [string]$TokenPattern = '\A[A-Za-z0-9][A-Za-z0-9.+_-]*\z'
    static [string[]]$Ops = @('install', 'upgrade', 'uninstall')
    static [string[]]$Scopes = @('machine', 'user')
    static [string[]]$EntryKeys = @('seq', 'op', 'id', 'version', 'source', 'scope')
    static [string[]]$RequiredKeys = @('seq', 'op', 'id', 'source')
    static [string[]]$DefaultSources = @('winget')
    static [string[]]$ForbiddenFlags = @(
        '--override', '--custom', '--location', '--manifest', '--ignore-security-hash',
        '--ignore-local-archive-malware-scan', '--force', '--dependency-source', '-m', '-o', '-l'
    )
    static [int]$MaxItems = 500
    static [int]$MaxSeq = 100000
    static [int]$MaxLineChars = 65536
    # winget's console bytes are relayed in chunks of at most this many bytes, as base64.
    static [int]$ChunkBytes = 4096
    # While winget is silent, a progress note goes to the parent this often. It is also
    # how soon the broker notices a closed pipe, so it bounds how long Ctrl+C takes.
    static [int]$TickMilliseconds = 500
    # How long the broker waits for a winget it ended to be gone.
    static [int]$StopMilliseconds = 2000
    # How long the broker waits for its plan. Once the plan is accepted it waits for the
    # next run request without a limit: user-route items between two admin items can
    # take many minutes. It still exits as soon as the parent exits or closes the pipe.
    static [int]$PlanSeconds = 120
    static [int]$ConnectMilliseconds = 10000
    static [int]$ToolTimeoutMilliseconds = 60000
    static [string]$PackageFamily = 'Microsoft.DesktopAppInstaller_8wekyb3d8bbwe'
    # Exit codes that mean the change applied but needs a restart.
    static [int[]]$RebootCodes = @(
        -1978334967,  # 0x8A150109 INSTALL_REBOOT_REQUIRED_TO_FINISH
        -1978334965,  # 0x8A15010B INSTALL_REBOOT_INITIATED
        3010,         # ERROR_SUCCESS_REBOOT_REQUIRED
        1641          # ERROR_SUCCESS_REBOOT_INITIATED
    )
}

<#
.SYNOPSIS
JSON reading and writing without PowerShell cmdlets.
#>
class BrokerJson {
    hidden [object]$_Serializer

    <#
    .SYNOPSIS
    Load the .NET Framework serializer from the GAC.
    #>
    BrokerJson() {
        $assembly = [System.Reflection.Assembly]::Load(
            'System.Web.Extensions, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35')
        $type = $assembly.GetType('System.Web.Script.Serialization.JavaScriptSerializer')
        $this._Serializer = [System.Activator]::CreateInstance($type)
        $this._Serializer.MaxJsonLength = [BrokerRules]::MaxLineChars
        $this._Serializer.RecursionLimit = 8
    }

    <#
    .SYNOPSIS
    Parse one JSON text; dictionaries, object[] arrays, and numeric types come back as .NET values.
    #>
    [object] Read([string]$text) {
        if ($text.Length -gt [BrokerRules]::MaxLineChars) {
            throw [BrokerRefusal]::new('message exceeds the line limit')
        }
        try {
            return $this._Serializer.DeserializeObject($text)
        } catch [System.ArgumentException] {
            throw [BrokerRefusal]::new('message is not JSON')
        } catch [System.InvalidOperationException] {
            throw [BrokerRefusal]::new('message is not JSON')
        }
    }

    <#
    .SYNOPSIS
    Serialize a dictionary as one compact line.
    #>
    [string] Write([System.Collections.IDictionary]$message) {
        return $this._Serializer.Serialize($message)
    }
}

<#
.SYNOPSIS
Validates the plan exactly as wingbay.elevation.protocol.PlanRules does.
#>
class PlanValidator {
    hidden [string[]]$_Sources

    <#
    .SYNOPSIS
    Create a validator for the allowlisted sources.
    #>
    PlanValidator([string[]]$sources) {
        $this._Sources = @($sources | ForEach-Object { $_.ToLowerInvariant() })
    }

    <#
    .SYNOPSIS
    Validate a decoded plan; any violation rejects the whole plan.
    #>
    [System.Collections.Generic.List[hashtable]] Validate([object]$raw) {
        if ($null -eq $raw -or $raw -isnot [object[]] -or $raw.Length -eq 0) {
            throw [BrokerRefusal]::new('plan must be a non-empty list')
        }
        if ($raw.Length -gt [BrokerRules]::MaxItems) {
            throw [BrokerRefusal]::new('plan has too many items')
        }
        $entries = [System.Collections.Generic.List[hashtable]]::new()
        $seen = [System.Collections.Generic.HashSet[int]]::new()
        foreach ($item in $raw) {
            $entry = $this.ValidateEntry($item)
            if (-not $seen.Add([int]$entry.seq)) {
                throw [BrokerRefusal]::new('plan repeats a seq')
            }
            $entries.Add($entry)
        }
        return $entries
    }

    <#
    .SYNOPSIS
    Validate one entry: known keys only, each value matching its rule.
    #>
    [hashtable] ValidateEntry([object]$item) {
        if ($item -isnot [System.Collections.Generic.IDictionary[string, object]]) {
            throw [BrokerRefusal]::new('plan entry must be a JSON object')
        }
        foreach ($key in $item.Keys) {
            if ([BrokerRules]::EntryKeys -cnotcontains $key) {
                throw [BrokerRefusal]::new("plan entry has an unknown key")
            }
        }
        foreach ($key in [BrokerRules]::RequiredKeys) {
            if (-not $item.ContainsKey($key)) {
                throw [BrokerRefusal]::new("plan entry is missing $key")
            }
        }
        $entry = @{
            seq    = $this._Seq($item['seq'])
            op     = $this._Token($item['op'], 'op', [BrokerRules]::Ops)
            id     = $this._Match($item['id'], 'id', [BrokerRules]::IdPattern)
            source = $this._Source($item['source'])
        }
        if ($item.ContainsKey('version')) {
            $entry.version = $this._Match($item['version'], 'version', [BrokerRules]::VersionPattern)
        }
        if ($item.ContainsKey('scope')) {
            $entry.scope = $this._Token($item['scope'], 'scope', [BrokerRules]::Scopes)
        }
        return $entry
    }

    hidden [int] _Seq([object]$value) {
        if (-not ($value -is [int] -or $value -is [long])) {
            throw [BrokerRefusal]::new('seq must be an integer')
        }
        if ($value -lt 1 -or $value -gt [BrokerRules]::MaxSeq) {
            throw [BrokerRefusal]::new('seq is out of range')
        }
        return [int]$value
    }

    hidden [string] _Match([object]$value, [string]$name, [string]$pattern) {
        if ($value -isnot [string] -or -not [regex]::IsMatch($value, $pattern)) {
            throw [BrokerRefusal]::new("$name is not valid")
        }
        return $value
    }

    hidden [string] _Token([object]$value, [string]$name, [string[]]$allowed) {
        if ($value -isnot [string] -or $allowed -cnotcontains $value) {
            throw [BrokerRefusal]::new("$name is not allowed")
        }
        return $value
    }

    hidden [string] _Source([object]$value) {
        $name = $this._Match($value, 'source', [BrokerRules]::SourcePattern)
        if ($this._Sources -notcontains $name.ToLowerInvariant()) {
            throw [BrokerRefusal]::new('source is not allowlisted')
        }
        return $name.ToLowerInvariant()
    }
}

<#
.SYNOPSIS
Builds the only command lines the broker can run.
#>
class ArgumentBuilder {
    <#
    .SYNOPSIS
    Return the winget arguments for a validated plan entry.
    #>
    static [string[]] Build([hashtable]$entry) {
        $tokens = [System.Collections.Generic.List[string]]::new()
        $tokens.Add($entry.op)
        $tokens.AddRange([string[]]@('--exact', '--id', $entry.id))
        if ($entry.ContainsKey('version')) { $tokens.AddRange([string[]]@('--version', $entry.version)) }
        $tokens.AddRange([string[]]@('--source', $entry.source))
        if ($entry.ContainsKey('scope')) { $tokens.AddRange([string[]]@('--scope', $entry.scope)) }
        $tokens.AddRange([string[]]@('--silent', '--disable-interactivity'))
        if ($entry.op -ne 'uninstall') {
            $tokens.AddRange([string[]]@('--accept-source-agreements', '--accept-package-agreements'))
        }
        [ArgumentBuilder]::Assert($tokens.ToArray())
        return $tokens.ToArray()
    }

    <#
    .SYNOPSIS
    Refuse any token that is not a plain word or one of the fixed flags.
    #>
    static [void] Assert([string[]]$tokens) {
        foreach ($token in $tokens) {
            if ([BrokerRules]::ForbiddenFlags -contains $token) {
                throw [BrokerRefusal]::new('forbidden flag')
            }
            $isFlag = $token.StartsWith('--')
            $plain = if ($isFlag) { $token.Substring(2) } else { $token }
            if (-not [regex]::IsMatch($plain, [BrokerRules]::TokenPattern)) {
                throw [BrokerRefusal]::new('unsafe argument')
            }
        }
    }

    <#
    .SYNOPSIS
    Join validated tokens; none contains spaces or quotes, so no quoting is needed.
    #>
    static [string] CommandLine([string[]]$tokens) {
        [ArgumentBuilder]::Assert($tokens)
        return ($tokens -join ' ')
    }
}

<#
.SYNOPSIS
Win32 calls the broker needs, built in memory (nothing compiled to disk).
#>
class NativeMethods {
    static [type]$Type = $null

    <#
    .SYNOPSIS
    Return the in-memory P/Invoke type, creating it once.
    #>
    static [type] Get() {
        if ($null -ne [NativeMethods]::Type) { return [NativeMethods]::Type }
        $name = [System.Reflection.AssemblyName]::new('WingbayBrokerNative')
        $assembly = [System.AppDomain]::CurrentDomain.DefineDynamicAssembly(
            $name, [System.Reflection.Emit.AssemblyBuilderAccess]::Run)
        $module = $assembly.DefineDynamicModule('WingbayBrokerNative')
        $builder = $module.DefineType('WingbayBrokerNative.Kernel32', 'Public, Class, Sealed')
        foreach ($method in 'GetNamedPipeServerProcessId', 'GetNamedPipeServerSessionId') {
            $pinvoke = $builder.DefinePInvokeMethod(
                $method, 'kernel32.dll',
                [System.Reflection.MethodAttributes]'Public, Static, PinvokeImpl, HideBySig',
                [System.Reflection.CallingConventions]::Standard,
                [bool], [type[]]@([System.IntPtr], [uint32].MakeByRefType()),
                [System.Runtime.InteropServices.CallingConvention]::Winapi,
                [System.Runtime.InteropServices.CharSet]::Unicode)
            [void]$pinvoke.DefineParameter(2, [System.Reflection.ParameterAttributes]::Out, 'value')
            # Without PreserveSig the BOOL return is read as an HRESULT and lost.
            $pinvoke.SetImplementationFlags([System.Reflection.MethodImplAttributes]::PreserveSig)
        }
        [NativeMethods]::Type = $builder.CreateType()
        return [NativeMethods]::Type
    }

    <#
    .SYNOPSIS
    Return the process id of the pipe server.
    #>
    static [uint32] ServerProcessId([System.IO.Pipes.PipeStream]$pipe) {
        [uint32]$value = 0
        $ok = [NativeMethods]::Get()::GetNamedPipeServerProcessId(
            $pipe.SafePipeHandle.DangerousGetHandle(), [ref]$value)
        if (-not $ok) { throw [BrokerRefusal]::new('cannot read the pipe server process id') }
        return $value
    }

    <#
    .SYNOPSIS
    Return the session id of the pipe server.
    #>
    static [uint32] ServerSessionId([System.IO.Pipes.PipeStream]$pipe) {
        [uint32]$value = 0
        $ok = [NativeMethods]::Get()::GetNamedPipeServerSessionId(
            $pipe.SafePipeHandle.DangerousGetHandle(), [ref]$value)
        if (-not $ok) { throw [BrokerRefusal]::new('cannot read the pipe server session id') }
        return $value
    }
}

<#
.SYNOPSIS
Verifies the pipe server is the broker's real parent, as the same user, in the same session.
#>
class ParentGuard {
    [System.Diagnostics.Process]$Parent

    <#
    .SYNOPSIS
    Check the three process ids agree and hold the parent's process handle.
    #>
    [void] Verify([int]$claimedPid, [uint32]$serverPid, [uint32]$serverSession) {
        $self = [System.Diagnostics.Process]::GetCurrentProcess()
        $realParent = [ParentGuard]::ParentOf($self.Id)
        if ($claimedPid -ne $realParent -or $claimedPid -ne [int]$serverPid) {
            throw [BrokerRefusal]::new('parent process check failed')
        }
        if ([int]$serverSession -ne $self.SessionId) {
            throw [BrokerRefusal]::new('pipe server is in another session')
        }
        # Holding the process object keeps its handle, so the id cannot be reused under us.
        $this.Parent = [System.Diagnostics.Process]::GetProcessById($claimedPid)
        if ($this.Parent.StartTime -gt $self.StartTime) {
            throw [BrokerRefusal]::new('parent started after the broker')
        }
        $owner = [ParentGuard]::OwnerSid($claimedPid)
        $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        if ($owner -ne $me) {
            throw [BrokerRefusal]::new('pipe server runs as another user')
        }
    }

    <#
    .SYNOPSIS
    True once the parent has exited.
    #>
    [bool] ParentExited() {
        return ($null -eq $this.Parent) -or $this.Parent.HasExited
    }

    <#
    .SYNOPSIS
    Return the WMI object for a process (System.Management is bound late).
    #>
    static [object] Wmi([int]$processId) {
        $type = [type]::GetType('System.Management.ManagementObject, System.Management, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b03f5f7f11d50a3a', $true)
        return [System.Activator]::CreateInstance($type, [object[]]@("Win32_Process.Handle='$processId'"))
    }

    <#
    .SYNOPSIS
    Return a process's parent id from WMI.
    #>
    static [int] ParentOf([int]$processId) {
        $process = [ParentGuard]::Wmi($processId)
        return [int]$process['ParentProcessId']
    }

    <#
    .SYNOPSIS
    Return a process owner's SID from WMI.
    #>
    static [string] OwnerSid([int]$processId) {
        $process = [ParentGuard]::Wmi($processId)
        $result = $process.InvokeMethod('GetOwnerSid', $null, $null)
        return [string]$result['Sid']
    }
}

<#
.SYNOPSIS
Finds Microsoft's winget.exe in the protected package folder and runs it.
#>
class WingetHost {
    [string]$Path

    <#
    .SYNOPSIS
    Resolve winget.exe from the App Installer package; never from PATH.
    #>
    [void] Resolve() {
        $managerType = [type]::GetType('Windows.Management.Deployment.PackageManager, Windows.Management.Deployment, ContentType=WindowsRuntime')
        $manager = [System.Activator]::CreateInstance($managerType)
        $package = $null
        foreach ($candidate in $manager.FindPackagesForUser('', [BrokerRules]::PackageFamily)) {
            if ($null -eq $package -or [WingetHost]::VersionOf($candidate) -gt [WingetHost]::VersionOf($package)) {
                $package = $candidate
            }
        }
        if ($null -eq $package) { throw [BrokerRefusal]::new('App Installer is not installed') }
        $root = [System.IO.Path]::Combine([System.Environment]::GetFolderPath('ProgramFiles'), 'WindowsApps')
        $folder = [System.IO.Path]::GetFullPath($package.InstalledLocation.Path)
        if (-not $folder.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
            throw [BrokerRefusal]::new('App Installer is outside the protected WindowsApps folder')
        }
        if ([string]$package.SignatureKind -notin @('Store', 'System')) {
            throw [BrokerRefusal]::new('App Installer package is not Store or System signed')
        }
        $exe = [System.IO.Path]::Combine($folder, 'winget.exe')
        [WingetHost]::AssertMicrosoftSigned($exe)
        $this.Path = $exe
    }

    <#
    .SYNOPSIS
    Return a package version as a comparable System.Version.
    #>
    static [version] VersionOf([object]$package) {
        $v = $package.Id.Version
        return [version]::new([int]$v.Major, [int]$v.Minor, [int]$v.Build, [int]$v.Revision)
    }

    <#
    .SYNOPSIS
    Require a valid Authenticode signature from Microsoft.

    .DESCRIPTION
    Windows verifies the signature (WinVerifyTrust), so a signature that was
    timestamped while its certificate was valid stays valid after the
    certificate expires. The cmdlet is imported by path from System32, a
    folder only administrators can change, because module autoloading is off.
    #>
    static [void] AssertMicrosoftSigned([string]$file) {
        $security = [System.IO.Path]::Combine([System.Environment]::GetFolderPath('System'), 'WindowsPowerShell', 'v1.0', 'Modules', 'Microsoft.PowerShell.Security', 'Microsoft.PowerShell.Security.psd1')
        Import-Module -Name $security -ErrorAction Stop
        $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $file
        if ([string]$signature.Status -ne 'Valid') {
            throw [BrokerRefusal]::new("winget.exe signature is not valid ($($signature.Status))")
        }
        $signer = $signature.SignerCertificate
        if ($null -eq $signer -or -not $signer.Subject.StartsWith('CN=Microsoft Corporation,', [System.StringComparison]::Ordinal)) {
            throw [BrokerRefusal]::new('winget.exe is not signed by Microsoft')
        }
    }

    <#
    .SYNOPSIS
    Start winget with validated tokens and redirected output, without a window.
    #>
    [System.Diagnostics.Process] Start([string[]]$tokens) {
        $info = [System.Diagnostics.ProcessStartInfo]::new($this.Path, [ArgumentBuilder]::CommandLine($tokens))
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $info.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        return [System.Diagnostics.Process]::Start($info)
    }

    <#
    .SYNOPSIS
    Run winget with validated tokens and return its exit code and standard output.
    #>
    [hashtable] Invoke([string[]]$tokens, [int]$timeoutMilliseconds) {
        $process = $this.Start($tokens)
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $null = $process.StandardError.ReadToEndAsync()
        if ($timeoutMilliseconds -gt 0 -and -not $process.WaitForExit($timeoutMilliseconds)) {
            throw [BrokerRefusal]::new('winget did not answer in time')
        }
        $process.WaitForExit()
        return @{ ExitCode = $process.ExitCode; Output = $stdout.Result }
    }
}

<#
.SYNOPSIS
Reads which allowlisted WinGet sources this machine has configured.
#>
class EnvironmentGuard {
    <#
    .SYNOPSIS
    Return the configured source names from "winget source export" output.
    #>
    static [string[]] Sources([BrokerJson]$json, [string]$exported) {
        $names = [System.Collections.Generic.List[string]]::new()
        foreach ($line in $exported -split "`r?`n") {
            if ([string]::IsNullOrWhiteSpace($line)) { continue }
            $source = $json.Read($line.Trim())
            if ($source -is [System.Collections.Generic.IDictionary[string, object]] -and $source['Name'] -is [string]) {
                $names.Add($source['Name'].ToLowerInvariant())
            }
        }
        return $names.ToArray()
    }

    <#
    .SYNOPSIS
    Return the allowlisted sources that are also configured on this machine.
    #>
    static [string[]] Allowed([string[]]$allowlist, [string[]]$configured) {
        return @($allowlist | Where-Object { $configured -contains $_.ToLowerInvariant() })
    }
}

<#
.SYNOPSIS
Append-only audit log in %ProgramData%\Wingbay, writable only by administrators.
#>
class AuditLog {
    [string]$Path

    <#
    .SYNOPSIS
    Create the log folder with an administrators-only write ACL when missing.
    #>
    AuditLog() {
        $folder = [System.IO.Path]::Combine([System.Environment]::GetFolderPath('CommonApplicationData'), 'Wingbay')
        if (-not [System.IO.Directory]::Exists($folder)) {
            $security = [System.Security.AccessControl.DirectorySecurity]::new()
            $security.SetAccessRuleProtection($true, $false)
            $inherit = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
            $none = [System.Security.AccessControl.PropagationFlags]::None
            foreach ($rule in @(
                    @('S-1-5-32-544', 'FullControl'), @('S-1-5-18', 'FullControl'), @('S-1-5-32-545', 'ReadAndExecute'))) {
                $sid = [System.Security.Principal.SecurityIdentifier]::new($rule[0])
                $security.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
                        $sid, [System.Security.AccessControl.FileSystemRights]$rule[1], $inherit, $none, 'Allow'))
            }
            [void][System.IO.Directory]::CreateDirectory($folder, $security)
        }
        $this.Path = [System.IO.Path]::Combine($folder, 'audit.log')
    }

    <#
    .SYNOPSIS
    Append one record: time, user, plan hash, arguments, and result.
    #>
    [void] Append([BrokerJson]$json, [string]$planHash, [string[]]$tokens, [string]$result) {
        $record = [ordered]@{
            time   = [System.DateTime]::UtcNow.ToString('o')
            user   = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            plan   = $planHash
            argv   = ($tokens -join ' ')
            result = $result
        }
        [System.IO.File]::AppendAllText($this.Path, $json.Write($record) + "`r`n", [System.Text.UTF8Encoding]::new($false))
    }
}

<#
.SYNOPSIS
The time, in UTC.
#>
class BrokerClock {
    [System.DateTime] Now() {
        return [System.DateTime]::UtcNow
    }
}

<#
.SYNOPSIS
The broker session: handshake, plan, and serial execution over the pipe.
#>
class BrokerSession {
    hidden [System.IO.Pipes.NamedPipeClientStream]$_Pipe
    hidden [System.IO.StreamReader]$_Reader
    hidden [System.IO.StreamWriter]$_Writer
    hidden [BrokerJson]$_Json
    hidden [ParentGuard]$_Guard
    hidden [WingetHost]$_Winget
    hidden [AuditLog]$_Audit
    hidden [bool]$_DryRun
    hidden [System.Collections.Generic.Dictionary[int, hashtable]]$_Frozen
    hidden [System.Collections.Generic.HashSet[int]]$_Done
    hidden [string]$_PlanHash
    # The clock _ReadLine measures the plan wait with: anything with a Now() method; tests replace it.
    hidden [object]$_Clock = [BrokerClock]::new()

    <#
    .SYNOPSIS
    Create a session; nothing connects until Run.
    #>
    BrokerSession([bool]$dryRun) {
        $this._Json = [BrokerJson]::new()
        $this._Guard = [ParentGuard]::new()
        $this._Winget = [WingetHost]::new()
        $this._DryRun = $dryRun
        $this._Frozen = [System.Collections.Generic.Dictionary[int, hashtable]]::new()
        $this._Done = [System.Collections.Generic.HashSet[int]]::new()
    }

    <#
    .SYNOPSIS
    Connect, verify, receive the plan, and serve run requests until done.
    #>
    [int] Run([string]$pipeName, [int]$parentPid, [string]$scriptPath) {
        try {
            $this._Connect($pipeName, $parentPid)
            $this._Send([ordered]@{ type = 'hello'; protocol = [BrokerRules]::ProtocolVersion; sha256 = [BrokerSession]::FileSha256($scriptPath) })
            $this._ReceivePlan()
            while ($this._Done.Count -lt $this._Frozen.Count) {
                $line = $this._ReadLine(0)
                if ($null -eq $line) { break }
                $this._Serve($line)
            }
            return [BrokerRules]::ExitOk
        } catch [BrokerRefusal] {
            [System.Console]::Error.WriteLine("Refused: $($_.Exception.Message)")
            $this._TrySend([ordered]@{ type = 'error'; reason = $_.Exception.Message })
            return [BrokerRules]::ExitRefused
        } catch [BrokerStopped] {
            return [BrokerRules]::ExitStopped
        } finally {
            if ($null -ne $this._Pipe) { $this._Pipe.Dispose() }
        }
    }

    <#
    .SYNOPSIS
    Return the lowercase SHA-256 of a file.
    #>
    static [string] FileSha256([string]$path) {
        return [BrokerSession]::HexSha256([System.IO.File]::ReadAllBytes($path))
    }

    hidden [void] _Connect([string]$pipeName, [int]$parentPid) {
        # Identification only: the pipe server may learn who we are but never act as us.
        $this._Pipe = [System.IO.Pipes.NamedPipeClientStream]::new(
            '.', $pipeName, [System.IO.Pipes.PipeDirection]::InOut, [System.IO.Pipes.PipeOptions]::None,
            [System.Security.Principal.TokenImpersonationLevel]::Identification)
        $this._Pipe.Connect([BrokerRules]::ConnectMilliseconds)
        $serverPid = [NativeMethods]::ServerProcessId($this._Pipe)
        $serverSession = [NativeMethods]::ServerSessionId($this._Pipe)
        $this._Guard.Verify($parentPid, $serverPid, $serverSession)
        $utf8 = [System.Text.UTF8Encoding]::new($false)
        $this._Reader = [System.IO.StreamReader]::new($this._Pipe, $utf8, $false, 4096, $true)
        $this._Writer = [System.IO.StreamWriter]::new($this._Pipe, $utf8, 4096, $true)
        $this._Writer.NewLine = "`n"
        $this._Writer.AutoFlush = $true
    }

    hidden [void] _ReceivePlan() {
        $line = $this._ReadLine([BrokerRules]::PlanSeconds)
        if ($null -eq $line) { throw [BrokerRefusal]::new('pipe closed before a plan arrived') }
        $message = $this._Message($line, @('type', 'items'), 'plan')
        $this._Winget.Resolve()
        $configured = [EnvironmentGuard]::Sources($this._Json, $this._Winget.Invoke(@('source', 'export'), [BrokerRules]::ToolTimeoutMilliseconds).Output)
        $allowed = [EnvironmentGuard]::Allowed([BrokerSession]::Allowlist(), $configured)
        $entries = [PlanValidator]::new($allowed).Validate($message['items'])
        foreach ($entry in $entries) {
            [void][ArgumentBuilder]::Build($entry)
            $this._Frozen[[int]$entry.seq] = $entry
        }
        $this._PlanHash = [BrokerSession]::TextSha256($line)
        $this._Send([ordered]@{ type = 'accepted'; seqs = [int[]]@($this._Frozen.Keys) })
    }

    hidden [void] _Serve([string]$line) {
        $message = $this._Message($line, @('type', 'seq'), 'run')
        $seq = $message['seq']
        if (-not ($seq -is [int]) -or -not $this._Frozen.ContainsKey($seq)) {
            throw [BrokerRefusal]::new('run names a seq outside the frozen plan')
        }
        if (-not $this._Done.Add($seq)) {
            throw [BrokerRefusal]::new('run repeats a seq')
        }
        $tokens = [ArgumentBuilder]::Build($this._Frozen[$seq])
        $this._Send([ordered]@{ type = 'progress'; seq = $seq; status = 'running' })
        $exitCode = 0
        if (-not $this._DryRun) {
            try {
                $exitCode = $this._Stream($seq, $tokens)
            } catch [BrokerStopped] {
                $this._Record($tokens, 'stopped')
                throw
            }
            $this._Record($tokens, "exit $exitCode")
        }
        $this._Send([ordered]@{
                type           = 'result'
                seq            = $seq
                exitCode       = $exitCode
                hresult        = $exitCode
                rebootRequired = ([BrokerRules]::RebootCodes -contains $exitCode)
            })
    }

    hidden [void] _Record([string[]]$tokens, [string]$result) {
        $this._Audit = if ($null -eq $this._Audit) { [AuditLog]::new() } else { $this._Audit }
        $this._Audit.Append($this._Json, $this._PlanHash, $tokens, $result)
    }

    <#
    .SYNOPSIS
    Run winget for one seq, relaying its console bytes as they arrive; return its exit code.

    .DESCRIPTION
    The bytes are sent as base64 data for the parent to show. While winget is
    silent, a progress note goes out every TickMilliseconds so the parent can
    follow WinGet's log and report what is still running. A send that fails
    means the parent closed the pipe: the user interrupted the run, or the
    parent is gone. The broker then ends this winget, so nothing more starts.
    #>
    hidden [int] _Stream([int]$seq, [string[]]$tokens) {
        $process = $this._Winget.Start($tokens)
        try {
            return $this._Relay($seq, $process)
        } catch [System.IO.IOException] {
            if ([BrokerSession]::_End($process)) {
                throw [BrokerStopped]::new('the parent closed the pipe')
            }
            throw
        }
    }

    <#
    .SYNOPSIS
    End a winget the broker started; true when it was still running and is gone now.

    .DESCRIPTION
    Only winget.exe ends. An installer it already started keeps running, since
    ending one part-way could break the program.
    #>
    hidden static [bool] _End([System.Diagnostics.Process]$process) {
        if ($process.HasExited) { return $false }
        try {
            $process.Kill()
        } catch [System.InvalidOperationException] {
            # It exited by itself in the meantime.
            return $false
        } catch [System.ComponentModel.Win32Exception] {
            # It is already ending; the wait below says whether it is gone.
            $null = $_
        }
        return $process.WaitForExit([BrokerRules]::StopMilliseconds)
    }

    hidden [int] _Relay([int]$seq, [System.Diagnostics.Process]$process) {
        $errors = $process.StandardError.ReadToEndAsync()
        $stream = $process.StandardOutput.BaseStream
        $buffer = [byte[]]::new([BrokerRules]::ChunkBytes)
        while ($true) {
            $read = $stream.ReadAsync($buffer, 0, $buffer.Length)
            while (-not $read.Wait([BrokerRules]::TickMilliseconds)) {
                $this._Send([ordered]@{ type = 'progress'; seq = $seq; status = 'running' })
            }
            $count = $read.Result
            if ($count -le 0) { break }
            $this._SendOutput($seq, $buffer, $count)
        }
        $process.WaitForExit()
        $rest = [System.Text.UTF8Encoding]::new($false).GetBytes([string]$errors.Result)
        for ($offset = 0; $offset -lt $rest.Length; $offset += [BrokerRules]::ChunkBytes) {
            $count = [System.Math]::Min([BrokerRules]::ChunkBytes, $rest.Length - $offset)
            $this._SendOutput($seq, [byte[]]$rest[$offset..($offset + $count - 1)], $count)
        }
        return $process.ExitCode
    }

    hidden [void] _SendOutput([int]$seq, [byte[]]$data, [int]$count) {
        $this._Send([ordered]@{ type = 'output'; seq = $seq; data = [System.Convert]::ToBase64String($data, 0, $count) })
    }

    hidden [System.Collections.Generic.IDictionary[string, object]] _Message([string]$line, [string[]]$keys, [string]$type) {
        $message = $this._Json.Read($line)
        if ($message -isnot [System.Collections.Generic.IDictionary[string, object]]) {
            throw [BrokerRefusal]::new('message must be a JSON object')
        }
        if ($message['type'] -cne $type -or $message.Count -ne $keys.Count) {
            throw [BrokerRefusal]::new("expected a $type message")
        }
        foreach ($key in $keys) {
            if (-not $message.ContainsKey($key)) { throw [BrokerRefusal]::new("expected a $type message") }
        }
        return $message
    }

    <#
    .SYNOPSIS
    Read one line; null once the parent closes the pipe.

    .DESCRIPTION
    With limitSeconds above 0, waiting longer is refused as an idle timeout;
    0 waits without a limit. Either way the wait ends when the parent exits.
    #>
    hidden [string] _ReadLine([int]$limitSeconds) {
        $task = $this._Reader.ReadLineAsync()
        $deadline = if ($limitSeconds -gt 0) { $this._Clock.Now().AddSeconds($limitSeconds) } else { $null }
        while (-not $task.Wait(500)) {
            if ($this._Guard.ParentExited()) { throw [BrokerRefusal]::new('parent exited') }
            if ($null -ne $deadline -and $this._Clock.Now() -gt $deadline) { throw [BrokerRefusal]::new('idle timeout') }
        }
        $line = $task.Result
        if ($null -ne $line -and $line.Length -gt [BrokerRules]::MaxLineChars) {
            throw [BrokerRefusal]::new('message exceeds the line limit')
        }
        return $line
    }

    hidden [void] _Send([System.Collections.IDictionary]$message) {
        $this._Writer.WriteLine($this._Json.Write($message))
    }

    hidden [void] _TrySend([System.Collections.IDictionary]$message) {
        try {
            if ($null -ne $this._Writer -and $this._Pipe.IsConnected) { $this._Send($message) }
        } catch [System.IO.IOException] {
            # The parent is gone; there is nobody left to tell.
            $null = $_
        }
    }

    <#
    .SYNOPSIS
    Return the allowlist: allowlist.json beside the broker (administrators only), else winget.
    #>
    static [string[]] Allowlist() {
        $file = [System.IO.Path]::Combine([System.Environment]::GetFolderPath('ProgramFiles'), 'Wingbay', 'allowlist.json')
        if (-not [System.IO.File]::Exists($file)) { return [BrokerRules]::DefaultSources }
        $value = [BrokerJson]::new().Read([System.IO.File]::ReadAllText($file))
        if ($value -isnot [object[]]) { throw [BrokerRefusal]::new('allowlist.json must be a JSON list') }
        return @($value | ForEach-Object {
                if ($_ -isnot [string] -or -not [regex]::IsMatch($_, [BrokerRules]::SourcePattern)) {
                    throw [BrokerRefusal]::new('allowlist.json has an invalid source')
                }
                $_.ToLowerInvariant()
            })
    }

    <#
    .SYNOPSIS
    Return the lowercase SHA-256 of a UTF-8 string.
    #>
    static [string] TextSha256([string]$text) {
        return [BrokerSession]::HexSha256([System.Text.UTF8Encoding]::new($false).GetBytes($text))
    }

    <#
    .SYNOPSIS
    Return the lowercase hex SHA-256 of bytes.
    #>
    static [string] HexSha256([byte[]]$data) {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        [byte[]]$digest = $sha.ComputeHash($data)
        $sha.Dispose()
        return [System.BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
    }
}
#endregion Classes

#region HelperFunctions
<#
.SYNOPSIS
Return the folder the broker must run from.
#>
function Get-BrokerHome {
    return [System.IO.Path]::Combine([System.Environment]::GetFolderPath('ProgramFiles'), 'Wingbay')
}
#endregion HelperFunctions

#region Main
function Main {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [string]$Pipe,
        [int]$ParentPid,
        [string]$ScriptPath
    )
    if ([string]::IsNullOrEmpty($Pipe) -or $ParentPid -lt 1) {
        throw 'Process: Start broker. Error: Missing -Pipe or -ParentPid. Cause: Started by hand. Solution: Let Wingbay start the broker.'
    }
    $expected = [System.IO.Path]::Combine((Get-BrokerHome), 'broker.ps1')
    if (-not [string]::Equals([System.IO.Path]::GetFullPath($ScriptPath), $expected, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Process: Start broker. Error: Wrong location. Cause: Running from $ScriptPath. Solution: Run 'wingbay broker install'."
    }
    $dryRun = -not $PSCmdlet.ShouldProcess('frozen plan items', 'Run winget')
    return [BrokerSession]::new($dryRun).Run($Pipe, $ParentPid, $ScriptPath)
}

# Dot-sourcing (tests) defines the classes without running the broker.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        $code = Main -Pipe $Pipe -ParentPid $ParentPid -ScriptPath $PSCommandPath -WhatIf:$WhatIfPreference
    } catch {
        [System.Console]::Error.WriteLine("Failed: $($_.Exception.Message)")
        $code = [BrokerRules]::ExitFailed
    }
    exit $code
}
#endregion Main
