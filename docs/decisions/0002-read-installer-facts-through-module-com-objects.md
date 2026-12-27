---
type: decision
status: accepted
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0002: Read Installer Facts Through the Module's Internal COM Objects

## Context and Problem Statement

Routing each item to the user or admin route ([ADR-0004](0004-route-items-by-installer-facts.md)) needs installer facts that WinGet's public PowerShell surface does not return: the applicable installer's elevation requirement, scope, installer type, and nested installer type, plus the installed scope and installer type. The WinGet COM API has them. This decision covers how the bridge (`src/wingbay/resources/bridge.ps1`) reaches that API.

## Decision Drivers

- Facts for 41 upgradable packages must be available within the time of a normal refresh (spike S2: full refresh 2.3 to 3.8 s).
- Every upgradable package should return facts; a missing fact routes as unknown and may cost an extra prompt.
- No new trust: use Microsoft's own module and API, not a parser of WinGet's human-readable output.
- A breaking change in the module must fail loudly, never route silently on bad data.

## Considered Options

1. Reach the COM objects inside Microsoft.WinGet.Client: `CatalogPackageCOM` by reflection, `ManagementDeploymentFactory` for `InstallOptions`, and `GetApplicableInstaller`.
2. Activate the WinGet COM API directly (`Microsoft.Management.Deployment.PackageManager`) without the module.
3. Parse `winget show` output for each package.

## Decision Outcome

Chosen option: "the module's internal COM objects", because spike S1 classified all 41 upgradable packages of 303 installed with facts for every one (driver 2), at about 5 ms per package warm (cold 1.1 s, warm 0.2 s for the batch; driver 1), using only Microsoft's module (driver 3). Spike S2 measured batch facts for 41 packages at 150 to 290 ms through the long-lived bridge.

### Consequences

- **Good**: Facts come from the same objects WinGet uses to choose an installer, including the preference for the installed scope and installer type.
- **Good**: One long-lived bridge serves list, search, and facts (spike S2: ping under 1 ms). Runs use `winget.exe` instead ([ADR-0012](0012-run-user-route-items-with-winget-exe.md)).
- **Bad**: `CatalogPackageCOM` and `ManagementDeploymentFactory` are internal to the module and can change in any release. Mitigations: a minimum module version of 1.28, a `hello` contract check that throws `contract:` errors when a type or property is missing, and `wingbay doctor` to report the module state.
- **Bad**: Users must install the module (`Install-Module Microsoft.WinGet.Client -Scope CurrentUser`). The bridge searches both the PowerShell 7 and Windows PowerShell module roots, under Documents and Program Files, and picks the newest version; `bridge.module_path` overrides it.
- **Neutral**: Facts read for the last list or search are cached by id in the bridge; a facts request for an id not in the cache returns nothing, and the item routes as unknown.

### Confirmation

`BridgeContract.check` rejects a module older than 1.28 or a protocol mismatch. Read-only integration tests (`uv run poe integration`) call `hello`, `list`, and `facts` against the real module.

## Options Detail

### Module Internal COM Objects

- **Good**: Proven in spike S1 with complete facts; uses Microsoft's supported module for activation.
- **Bad**: Depends on internal names; a module update can break it.

### Direct COM Activation

- **Good**: No module dependency; uses the public WinRT API.
- **Bad**: Activation from an unpackaged process needs the setup the module's factory already performs; spike S1a probed direct activation, and its result is not recorded in the repository, so this option is not proven.

### Parse `winget show`

- **Good**: No internal dependencies.
- **Bad**: One process per package (far slower than 5 ms per package); localized, human-oriented text that can change; elevation requirement and nested types are not reliably shown.

## More Information

- **Re-evaluate when**: the module exposes these facts publicly, or a module release breaks the contract check.
- **Evidence**: spikes S1 and S2, run before the first release. Their scripts were never committed, so this record states the outcomes as reported.
