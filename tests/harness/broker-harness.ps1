<#
.SYNOPSIS
Run the broker without elevation for tests.

.DESCRIPTION
Dot-sources broker.ps1 (which skips its Main) and runs a dry-run session.
This bypasses only the Program Files location check; the parent, session,
pipe, plan, and environment checks still apply. Never used by the app.

.PARAMETER BrokerPath
Path of the broker.ps1 under test.

.PARAMETER PipeName
Pipe the test created.

.PARAMETER ServerPid
Process id the broker must find as its parent and pipe server.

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
    [int]$ServerPid
)

$PSModuleAutoloadingPreference = 'None'
$ErrorActionPreference = 'Stop'

# Names differ from broker.ps1's own parameters, which dot-sourcing overwrites.
$harnessBroker = [System.IO.Path]::GetFullPath($BrokerPath)
$harnessPipe = $PipeName
$harnessPid = $ServerPid
. $harnessBroker
try {
    exit [BrokerSession]::new($true).Run($harnessPipe, $harnessPid, $harnessBroker)
} catch {
    [System.Console]::Error.WriteLine($_.Exception.Message)
    exit 4
}
