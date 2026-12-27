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

# ADR-0013: Use jq as the End-to-End Test Package

## Context and Problem Statement

Performance budgets need one real install and uninstall: unit tests with a fake `winget` cannot show whether the relay spins while a real installer runs. The test runs on a fresh Windows CI runner, never on a developer machine unless asked. It needs a package whose install is fast, harmless, and repeatable. This decision covers `tests/e2e/test_performance.py` and the `e2e` CI job.

## Decision Drivers

- No administrator rights, no UAC, and no reboot.
- No services, drivers, shell extensions, or startup entries; uninstall leaves nothing behind.
- Small download, so network time does not dominate the budget.
- A pinned version, so the same bytes are tested every time and a new release cannot break CI.
- A well-known publisher in the `winget` source with a stable package id.

## Considered Options

1. `jqlang.jq` 1.8.1: the jq command-line JSON processor, a single portable executable.
2. A small GUI app with an MSI or EXE installer.
3. A package from a private test source with a synthetic installer.

## Decision Outcome

Chosen option: "`jqlang.jq` 1.8.1", because it is a portable package: WinGet downloads one small executable, checks its hash, copies it into the user's WinGet packages folder, and adds a link. It installs with `--scope user`, needs no elevation, and its uninstall removes the file and the link.

### Consequences

- **Good**: The run takes seconds, so budgets measure Wingbay, not the network.
- **Good**: The test exercises download, hash verification, install, and uninstall through the real `winget.exe`.
- **Bad**: A portable install has no installer process, so the heartbeat's process list and installer exit codes are not exercised; unit tests cover them with the fake.
- **Neutral**: If version 1.8.1 is removed from the source, the test fails visibly and the pin moves to another published version.

### Confirmation

The `e2e` job sets `WINGBAY_E2E_INSTALL=1`, installs and removes the package, and publishes `reports/perf.json`. Without the variable, the test is skipped.

## More Information

- **Re-evaluate when**: the package changes installer type, or a case needs an installer process; then add a second, still user-scope package.
