---
type: decision
status: accepted
authority: informative
criticality: high
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0018: Run the Broker with WinGet Settings That Skip a Check

## Context and Problem Statement

Three WinGet admin settings (`LocalManifestFiles`, `InstallerHashOverride`, and `LocalArchiveMalwareScanOverride`) and the App Installer policies that force them each allow one flag that skips a check: `--manifest`, `--ignore-security-hash`, and `--ignore-local-archive-malware-scan`. Up to 0.8.0 the broker refused to run while any of them was on. It said so only after its UAC prompt, so a user who had turned one on to test their own manifests got a broker that never worked, and 0.8.0 added an unelevated check so Review could say so first. The broker never passes those flags: its argument builder cannot produce them and its `ForbiddenFlags` check rejects them. The question is whether the refusal is worth that cost. This decision covers `EnvironmentGuard` in `src/wingbay/resources/broker.ps1`, the settings check in `src/wingbay/backend/winget_settings.py`, and the warning before a run.

## Decision Drivers

- The broker's single UAC prompt works on a PC where the user tests their own manifests.
- An elevated process never accepts more than it does today: no new flag, field, or input.
- The user knows when a setting on their PC lets other programs skip a WinGet check, and how to turn it off.
- The user is not asked the same question on every run.

## Considered Options

1. Run the broker with the settings on, and warn once per setting before a run.
2. Keep refusing, and explain the refusal before the UAC prompt (0.8.0).
3. Run the broker with the settings on, and say nothing.

## Decision Outcome

Chosen option: "run the broker with the settings on, and warn once per setting before a run", because the refusal only guarded against a mistake in checks that a contract test now pins, while it blocked the broker for a real group of users. The warning keeps the user informed without asking on every run.

- The broker no longer reads `winget settings export` or the App Installer policies. Its `ForbiddenFlags` still lists all three flags, and a contract test fails if a flag a risky setting allows is missing from it.
- Before a run, the app reads the settings and policies unelevated. For each one that is on and not yet accepted, Review shows a dialog that says what it allows, how to turn it off, and that WinGBay never uses it; the default answer is Go Back. Continue records the names in `acknowledged.json` in the settings folder (`$XDG_CONFIG_HOME/wingbay/`, by default `~/.config/wingbay/`). A setting turned on later is explained again.
- The CLI prints the same warning. A typed yes at its prompt accepts it; `--yes` warns but accepts nothing, because no one answered the question.
- `wingbay doctor` lists each setting that is on as a warning, never a failure, and says whether it was accepted.
- The acknowledgement file is user interface state only. The broker never reads it and nothing elevated trusts it.

### Consequences

- **Good**: The broker works on PCs with these settings on: one UAC prompt per run instead of one per step.
- **Good**: The elevated surface shrinks: the broker no longer runs `winget settings export` or reads the policy key.
- **Bad**: The broker no longer has a second line of defense if a future change let one of these flags through its argument checks. The contract test is the remaining guard.
- **Bad**: The broker script changed, so its pinned hash changed: everyone must run `wingbay broker install` again (one UAC prompt). Until then Review shows `Broker Outdated` and admin steps prompt one by one.
- **Neutral**: Another program running as the user could already use these flags whether or not WinGBay runs; the warning names the risk but does not change it.

### Confirmation

`tests/contract/test_powershell_contracts.py::test_the_broker_forbids_every_flag_a_risky_setting_allows`, the Pester tests for `BrokerRules`, and the UX-32 tests in `tests/ux/test_ux_contract.py`.

## More Information

- Alternative 2 was rejected because it leaves the broker unusable for the users most likely to have these settings on, for a protection the argument checks already give.
- Alternative 3 was rejected because the user would not learn that their PC lets other programs skip WinGet's checks.
- **Re-evaluate when**: the broker gains any way to pass a flag chosen by the app, or WinGet adds a setting that changes how an install by id behaves.
