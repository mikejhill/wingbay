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

# ADR-0028: Test Real Packages on a PC in Use

## Context and Problem Statement

[ADR-0013](0013-use-jq-as-the-end-to-end-test-package.md) installs and removes one portable package on a CI runner. Upgrades, the queue, pins set from the app, installers that run a process, and the broker were still checked by hand. The maintainer wants the whole path checked automatically, on CI and on their own PCs. The question is which packages such a test may change, and what keeps the rest of a PC in use safe. This decision covers `tests/e2e/test_real_packages.py`, the broker test in `tests/e2e/test_self_upgrade.py`, and the `e2e` CI job.

## Decision Drivers

- A test never changes a package, a pin, or a broker that was there before it.
- What proves a change is WinGet and the file system, not Wingbay's own reading.
- The same command works on a CI runner and on a PC in use, without a UAC prompt on the latter.

## Considered Options

- Harmless packages from the `winget` source, guarded, on CI and on a PC in use.
- The same packages, on CI runners only.
- Windows Sandbox or a virtual machine on the PC.

## Decision Outcome

Chosen option: "Harmless packages from the `winget` source, guarded, on CI and on a PC in use", because a PC in use has the package list, pins, and WinGet settings that a fresh machine lacks.

| Package | Why | Runs with |
| --- | --- | --- |
| `chmln.sd` | A portable program in a zip: WinGet unpacks and links it | `WINGBAY_E2E_INSTALL=1` |
| `JohnMacFarlane.Pandoc` | A per-user MSI: a real installer process, no administrator rights | `WINGBAY_E2E_INSTALL=1` |
| `WinDirStat.WinDirStat` | A per-machine MSI: needs administrator rights, so it goes through the broker | `WINGBAY_E2E_BROKER=1` as well |

- Each test starts by looking for its packages and skips, with the reason, when one is already installed. The `jqlang.jq` test of ADR-0013 now does the same.
- It installs an older version, upgrades it, and removes it. The older version is pinned; the newer one is whatever the source offers, because a real upgrade goes there.
- Afterwards it removes what is left, also after a failure, and checks that every other package is still installed and every other pin is the same.
- Settings, history, and logs go to temporary folders.
- The broker tests install and remove the broker, so they are only for throwaway machines. They skip when a broker is already installed. GitHub's Windows runners elevate without a UAC prompt, which lets the real broker run there unattended.

### Consequences

- **Good**: Upgrades, pins, the queue, MSI installs, the broker, and the broker update after a self-upgrade are checked on every pull request.
- **Bad**: The run downloads about 100 MB and depends on the publishers' download servers.
- **Bad**: The UAC prompt itself is not covered; only a person can answer it.

### Confirmation

The `e2e` job sets both variables. On a PC in use, `docs/testing.md` gives the command.

## More Information

ADR-0003 (the broker), ADR-0013 (the performance test package), ADR-0027 (self-upgrade).
