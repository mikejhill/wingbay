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
- On a PC in use nothing asks for administrator approval: a prompt that nobody answers blocks every later installation.

## Considered Options

- Harmless packages from the `winget` source, guarded, on CI and on a PC in use.
- The same packages, on CI runners only.
- Windows Sandbox or a virtual machine on the PC.

## Decision Outcome

Chosen option: "Harmless packages from the `winget` source, guarded, on CI and on a PC in use", because a PC in use has the package list, pins, and WinGet settings that a fresh machine lacks.

| Package | Why | Runs with |
| --- | --- | --- |
| `chmln.sd`, `sharkdp.hyperfine` | A portable program in a zip: WinGet unpacks and links it, and no installer runs | `WINGBAY_E2E_INSTALL=1` |
| `WinMerge.WinMerge` | A setup program with a per-user and an all-users choice, which an upgrade must keep | `WINGBAY_E2E_THROWAWAY=1` as well |
| `WinDirStat.WinDirStat` | An all-users MSI: it needs administrator rights, so it goes through the broker | `WINGBAY_E2E_THROWAWAY=1` as well |

- A PC in use gets portable packages only. A manifest cannot promise that a setup program stays quiet: the per-user installer of Meld asks for administrator rights, and WinGet upgraded a per-user Pandoc MSI with the all-users one.
- Each test starts by looking for its packages and skips, with the reason, when one is already installed. The `jqlang.jq` test of ADR-0013 now does the same.
- Before each change it reads the plan, and stops when the plan holds another package or expects a UAC prompt: nobody may be there to answer.
- It installs an older version, upgrades it, and removes it. The older version is pinned; the newer one is whatever the source offers, because a real upgrade goes there.
- Afterwards it removes what is left, also after a failure, and checks that every other package is still installed and every other pin is the same.
- Settings, history, and logs go to temporary folders.
- `WINGBAY_E2E_THROWAWAY=1` is only for machines that are thrown away. Its broker tests install and remove the broker. They skip when a broker is already installed. GitHub's Windows runners elevate without a UAC prompt, which lets the real broker run there unattended.

### Consequences

- **Good**: Upgrades, pins, the queue, setup programs, an MSI, the broker, and the broker update after a self-upgrade are checked on every pull request.
- **Bad**: The run downloads about 50 MB and depends on the publishers' download servers.
- **Bad**: The UAC prompt itself is not covered; only a person can answer it.

### Confirmation

The `e2e` job sets both variables. On a PC in use, `docs/testing.md` gives the command.

## More Information

ADR-0003 (the broker), ADR-0013 (the performance test package), ADR-0027 (self-upgrade).
