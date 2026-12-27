---
type: decision
status: superseded
authority: informative
criticality: normal
review:
  status: unreviewed
superseded_by: ./0029-divide-code-by-feature.md
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0005: Define Core Ports in core/ports.py, Enforced by import-linter

## Context and Problem Statement

The routing, planning, selection, and execution rules must be testable without Windows, WinGet, or a terminal, and shared by the CLI and the TUI. The adapters (bridge, broker, fake backend) and interfaces (CLI, TUI) must not leak into those rules. This decision covers `src/wingbay/core/ports.py` and the import-linter contracts in `pyproject.toml`.

## Considered Options

1. Ports as `typing.Protocol` classes in `wingbay.core.ports`, adapters wired only in `wingbay.__main__`, and import-linter contracts that fail the build on a forbidden import.
2. The same layering by convention, checked only in code review.

## Decision Outcome

Chosen option: "Protocols in `core/ports.py` with import-linter contracts", because a forbidden import (for example `subprocess` or `textual` in the core) then fails `uv run poe check` on the pull request instead of depending on a reviewer noticing it.

The contracts: the core and models import nothing outside the domain (no `backend`, `elevation`, `tui`, `cli`, `config`, `textual`, `subprocess`, or `ctypes`); `elevation.protocol` is pure; `backend`, `tui`, and `elevation.launcher` are independent; and the TUI never imports adapters. [architecture.md](../architecture.md#import-contracts) lists them in full.

### Consequences

- **Good**: The core and protocol run on Linux, which makes Linux mutation testing possible ([ADR-0007](0007-run-mutation-testing-on-linux-with-80-percent-floor.md)), and `--demo` swaps in the fake backend with no interface changes.
- **Good**: The contracts are executable documentation of the architecture.
- **Bad**: Contracts list module names; renaming or adding a package requires updating `pyproject.toml`, or the new package is unguarded.

### Confirmation

`uv run poe imports`, part of `uv run poe check` and CI.
