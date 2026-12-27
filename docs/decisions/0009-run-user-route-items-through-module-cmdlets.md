---
type: decision
status: superseded
authority: historical
criticality: normal
review:
  status: unreviewed
superseded_by: ./0012-run-user-route-items-with-winget-exe.md
extensions:
  decision_makers: []
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0009: Run User-Route Items Through the Module Cmdlets

> Superseded by [ADR-0012](0012-run-user-route-items-with-winget-exe.md): the cmdlets busy-wait for their operation and report no progress.

## Context and Problem Statement

User-route items run unelevated in the bridge process, which already has the Microsoft.WinGet.Client module loaded. The run needs a reliable result per item: success, the installer's exit code, the WinGet error code, and whether a restart is needed. This decision covers the bridge's `run` request in `bridge.ps1` and `BridgeRunner` in `backend/bridge.py`. Admin items run through the broker, which uses `winget.exe` ([ADR-0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md)).

## Considered Options

1. `Install-WinGetPackage`, `Update-WinGetPackage`, and `Uninstall-WinGetPackage` with `-MatchOption Equals` and `-Mode Silent`, inside the bridge.
2. Start `winget.exe` from the bridge or from Python and parse its exit code and output.
3. Call the COM `PackageManager` install methods directly with progress callbacks.

## Decision Outcome

Chosen option: "the module cmdlets", because they return structured result objects (`Status`, `InstallerErrorCode` or `UninstallerErrorCode`, `ExtendedErrorCode`, `RebootRequired`) through the session the bridge already holds, with no output parsing.

### Consequences

- **Good**: Results map directly to `ItemResult`, including restart-needed status (UX-08) and named WinGet error codes.
- **Good**: No second WinGet process type on the user route; one module session serves list, facts, and runs.
- **Bad**: The cmdlets report only the final result, so the Run screen shows "running" and then the result, with no download or install stage progress.
- **Neutral**: User-route and admin-route items use different execution paths (cmdlets and `winget.exe`), so their messages can differ in wording; both map exit codes through `ExitCodes` in `models.py`.

### Confirmation

Bridge Pester tests cover the `run` request shape; `BridgeRunner.result` is unit-tested with synthetic results. No test runs a real install.

## More Information

- **Re-evaluate when**: the cmdlets expose progress, or stage-level progress becomes a UX requirement; option 3 would then be the candidate.
