<#
.SYNOPSIS
Run the broker without elevation for tests.

.DESCRIPTION
Dot-sources broker.ps1 (which skips its Main) and runs a dry-run session.
With -Waiting, each item instead starts an in-box program that waits until it
is ended and changes nothing, and the audit log is not written.
This bypasses only the Program Files location check; the parent, session,
pipe, plan, and environment checks still apply. Never used by the app.

.PARAMETER BrokerPath
Path of the broker.ps1 under test.

.PARAMETER PipeName
Pipe the test created.

.PARAMETER ServerPid
Process id the broker must find as its parent and pipe server.

.PARAMETER Waiting
Start waitfor.exe in place of winget for each item.

.EXAMPLE
powershell.exe -NoProfile -File tests\harness\broker-harness.ps1 -BrokerPath src\wingbay\resources\broker.ps1 -PipeName wingbay-0123456789abcdef0123456789abcdef -ServerPid 4242
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$BrokerPath,

    [Parameter(Mandatory)]
    [string]$PipeName,

    [Parameter(Mandatory)]
    [int]$ServerPid,

    [switch]$Waiting
)

$PSModuleAutoloadingPreference = 'None'
$ErrorActionPreference = 'Stop'

# Names differ from broker.ps1's own parameters, which dot-sourcing overwrites.
$harnessBroker = [System.IO.Path]::GetFullPath($BrokerPath)
$harnessPipe = $PipeName
$harnessPid = $ServerPid
$harnessWaiting = $Waiting.IsPresent
. $harnessBroker

# Created from text because the base classes exist only after the dot-sourcing above.
$doubles = [scriptblock]::Create(@'
class WaitingWinget : WingetHost {
    [System.Diagnostics.Process] Start([string[]]$tokens) {
        if ($tokens[0] -eq 'source') { return ([WingetHost]$this).Start($tokens) }
        $this.Path = [System.IO.Path]::Combine([System.Environment]::SystemDirectory, 'waitfor.exe')
        return ([WingetHost]$this).Start([string[]]@('WingbayNeverSent'))
    }
}
class SilentAudit : AuditLog {
    [void] Append([BrokerJson]$json, [string]$planHash, [string[]]$tokens, [string]$result) {}
}
'@)
try {
    $session = [BrokerSession]::new(-not $harnessWaiting)
    if ($harnessWaiting) {
        . $doubles
        $session._Winget = New-Object -TypeName WaitingWinget
        # Skips the constructor, which would create the folder in ProgramData.
        $session._Audit = [System.Runtime.Serialization.FormatterServices]::GetUninitializedObject(('SilentAudit' -as [type]))
    }
    exit $session.Run($harnessPipe, $harnessPid, $harnessBroker)
} catch {
    [System.Console]::Error.WriteLine($_.Exception.Message)
    exit 4
}
