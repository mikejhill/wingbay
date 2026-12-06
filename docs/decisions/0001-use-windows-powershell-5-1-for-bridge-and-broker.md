---
type: decision
status: proposed
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: []
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0001: Use Windows PowerShell 5.1 for the Bridge and the Broker

## Context and Problem Statement

WinGBay reads WinGet through the Microsoft.WinGet.Client module and the WinGet COM API it wraps (`Microsoft.Management.Deployment`), and runs elevated items with a PowerShell script. The project otherwise prefers PowerShell 7 for scripts. This decision covers which PowerShell host runs `src/wingbay/resources/bridge.ps1` and `src/wingbay/resources/broker.ps1`, and it is an explicit exception to the PowerShell 7 preference.

## Decision Drivers

- The bridge must activate the module's COM objects and read installer facts through them on the target machines (see [ADR-0002](0002-read-installer-facts-through-module-com-objects.md)).
- The broker must load no modules and use only types that ship with Windows, so its trust surface is the OS plus one script.
- The host must exist on every supported Windows 10 and 11 machine without an extra install, because the broker runs elevated and must not depend on a user-installed runtime.
- The host must be resolvable from a protected location (`System32`), not from `PATH`.

## Considered Options

1. Windows PowerShell 5.1 (`powershell.exe`, in box) for both.
2. PowerShell 7 (`pwsh.exe`) for both.
3. PowerShell 7 for the bridge and Windows PowerShell 5.1 for the broker.

## Decision Outcome

Chosen option: "Windows PowerShell 5.1 for both", because in the spikes the module's COM activation and Windows Runtime access worked in 5.1 and not in PowerShell 7 on the test machine (driver 1), and 5.1 is in box under `System32` on every supported Windows version (drivers 3 and 4).

### Consequences

- **Good**: No runtime to install for the elevated path; the broker's path is `%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe`, resolved through the known-folder API.
- **Good**: The broker can use .NET Framework types (`System.Web.Extensions` JSON, `System.Management` WMI, `System.IO.Pipes`) from the GAC, with no module import.
- **Bad**: Scripts must stay compatible with PowerShell 5.1 syntax and .NET Framework 4.x APIs; newer language features are off limits.
- **Bad**: PSScriptAnalyzer runs from PowerShell 7 (`uv run poe psscriptanalyzer`) while the scripts run in 5.1, so a 5.1-only problem can slip past lint; Pester runs in 5.1 to cover this.

### Confirmation

`BridgeCommand.powershell()` and `BrokerInstallation.powershell_path` build the 5.1 path; `wingbay doctor` reports whether it exists. The bridge `hello` reports the PowerShell version it runs in.

## Options Detail

### Windows PowerShell 5.1

- **Good**: In box on all supported Windows versions, under `System32`.
- **Good**: COM and Windows Runtime activation for the module worked in the spikes.
- **Bad**: Frozen language and runtime; slower startup than a native process (spike S2 measured about 0.5 s to spawn the bridge).

### PowerShell 7

- **Good**: The project's preferred host; modern language and .NET.
- **Bad**: The module's COM activation did not work in PowerShell 7 on the spike machine, which breaks driver 1.
- **Bad**: Not in box; the elevated broker would depend on a user-installed or separately updated runtime.

### PowerShell 7 for the Bridge, 5.1 for the Broker

- **Good**: Uses the preferred host where elevation is not involved.
- **Bad**: Still fails driver 1 for the bridge, and doubles the hosts to support and test.

## More Information

- **Re-evaluate when**: the module's COM activation works in PowerShell 7 on supported Windows versions, or Windows ships PowerShell 7 in box.
- **Evidence**: spike scripts in `spikes/` (S1 and S2). The failing PowerShell 7 attempt is not kept as a separate spike script; this record states the outcome as reported.
