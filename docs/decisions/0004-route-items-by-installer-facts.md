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

# ADR-0004: Route Each Item to User or Admin from Installer Facts

## Context and Problem Statement

Each plan item runs either as the user (with an unelevated `winget.exe`, [ADR-0012](0012-run-user-route-items-with-winget-exe.md)) or as administrator (through the broker, or with the installer's own prompt). Routing too much to admin runs user-scope installers elevated and can install them for the wrong account; routing too little costs extra prompts. This decision covers the rules in `src/wingbay/planning/router.py` and the fact collection in `bridge.ps1` that feeds them.

## Decision Drivers

- Least privilege: an item goes to admin only when its facts say it needs administrator rights (P1).
- Every routing decision has a reason the user can read on Review (P4).
- Unknown facts never block a plan; they route by a setting (`routing.unknown`).
- The rules are a pure function, testable without WinGet.

## Considered Options

1. Rules over installer facts (elevation requirement, scope, installer type, nested type, installed scope and type), with a reason per decision.
2. Route everything to admin when the broker is ready.
3. Route everything to the user and let installers prompt.

## Decision Outcome

Chosen option: "rules over installer facts", because it is the only option that keeps user-scope installers unelevated (driver 1) while sending machine installers to the single broker prompt, and each rule maps to a readable reason (driver 2).

The rules, in order:

1. Install and upgrade with no applicable installer for this PC: blocked. Review says so, the run skips the item, and no route override can unblock it.
2. Microsoft Store source: user.
3. Uninstall follows where the package is installed: installed scope `System` goes to admin; `User` goes to user; MSIX, Store, and portable installs go to user; otherwise the `routing.unknown` setting decides.
4. Install and upgrade use the elevation requirement first: `ElevationRequired` and `ElevatesSelf` go to admin; `ElevationProhibited` goes to user and cannot be promoted.
5. With `Unknown` elevation: MSIX, Store, and portable installers go to user; `System` scope with a machine installer type (MSI, WiX, Burn, EXE, Inno, Nullsoft) goes to admin; `User` scope goes to user; a scope-less machine installer upgrading an all-users install goes to admin; anything else follows `routing.unknown` (`user` by default, `admin`, or `ask`).
6. For a zip installer, the nested installer type is the effective type.

Fact collection rules in the bridge:

- Scopes use the COM API's spelling, `System` for machine scope; the domain also accepts `Machine` as `System`.
- Installs ask `GetApplicableInstaller` with scope `Any`. Upgrades ask with the installed scope, then with `<Scope>OrUnknown`, which also accepts manifests that declare no scope. They never fall back to `Any`: WinGet's own upgrade keeps the installed scope, so an installer found only under `Any` would fail at run time with `0x8A150010` (no applicable installer).
- Runs keep the same choice: upgrades on both routes pass no `--scope`, which makes `winget upgrade` keep the installed scope the same way. A strict `System` or `User` scope rejects scope-less manifests.
- Upgrades prefer the installed installer type, then drop that preference if no installer matches.

### Consequences

- **Good**: User-scope packages never run elevated, and Review shows why each item is where it is.
- **Good**: The router is pure and covered by unit and property tests across every fact combination.
- **Bad**: Packages with incomplete manifests route by the `routing.unknown` setting and may show an installer's own prompt during an otherwise unattended run.
- **Neutral**: Users can run an item as the user (`u`) or as administrator (`a`) on Review, or go back to its default route (`d`); `ElevationProhibited` items cannot be promoted.

### Confirmation

Unit and Hypothesis tests for `ElevationRouter`; the Review screen and CLI plan show the route and reason for every item.

## Options Detail

### Rules Over Installer Facts

- **Good**: Least privilege with readable reasons.
- **Bad**: Depends on manifest quality; needs the facts from [ADR-0002](0002-read-installer-facts-through-module-com-objects.md).

### Everything to Admin

- **Good**: One prompt, no facts needed.
- **Bad**: Runs user-scope installers elevated, which can install them for the administrator profile or machine-wide; fails driver 1.

### Everything to User

- **Good**: No elevated code.
- **Bad**: One prompt per elevating installer; equivalent to having no broker.

## More Information

- **Related ADRs**: [ADR-0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md).
- **Re-evaluate when**: WinGet manifests or the COM API add a field that states the required privilege directly.
