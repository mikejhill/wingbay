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
  supersedes: [ADR-0005]
---

# ADR-0029: Divide Code by Feature

## Context and Problem Statement

[ADR-0005](0005-define-ports-in-core-enforced-by-import-linter.md) divided `src/wingbay/` by technical role: `core`, `backend`, and `elevation`, with shared `models.py`, `exceptions.py`, `relay.py`, and `core/ports.py`. Since then Wingbay gained pins, a queue, history, dependencies, risky-setting warnings, and self-upgrade, and each one was spread over those folders: pins alone took up parts of five files. The maintainer asked for the package to follow the layout of their architecture standard, which divides code by feature. This decision covers the package layout under `src/wingbay/` and the import-linter contracts in `pyproject.toml`.

## Decision Drivers

1. The code of one capability is in one folder, whose name says what it does.
2. The rules stay testable without Windows, WinGet, or a terminal, as in ADR-0005.
3. Every layout rule fails `uv run poe check` when it is broken.
4. Behavior, the command line, and startup time do not change, and `broker.ps1` keeps its hash, so nobody has to reinstall the broker.

## Considered Options

1. One package per feature, each with one public surface, and `core/` and `adapters/` inside the larger ones.
2. Keep the role packages of ADR-0005.
3. Features as separate uv workspace packages.

## Decision Outcome

Chosen option: "one package per feature", because it is the only option that meets driver 1 without separate builds that nothing needs, and import-linter can check all of its rules (driver 3).

- The features are `packages`, `pins`, `planning`, `history`, `risks`, `runs`, `broker`, `settings`, `self_upgrade`, and `demo`. `shared` holds only what two or more of them use. [architecture.md](../architecture.md#packages) says what each one holds.
- A feature's `__init__.py` is its public surface. Other features, the interfaces, and the composition root import only from it.
- A feature with several adapters has `core/` (values, rules, and `typing.Protocol` ports) and `adapters/`. A smaller one keeps flat modules.
- The feature that needs a port owns it: `runs` declares the broker ports, and `broker` implements them. That keeps the features in one order without cycles.
- `cli.py`, `tui/`, and the wording both share (`labels.py` and `messages.py`) stay beside the features as the interfaces. `__main__.py` stays the only place that wires adapters.
- The PowerShell files stay in `resources/`, because the build, the linter, and the broker hash all address them there.

### Consequences

- **Good**: A change to one capability stays in its folder, and a new feature fails the import check until it is given a place in the order.
- **Good**: The checks are stricter than before: they also cover imports between features and that shared code imports no feature.
- **Good**: Importing the command line took a median of 608 ms after the move and 609 ms before it, over 15 runs on one PC.
- **Bad**: Accepted records and old pull requests name the old paths. The table below maps them.
- **Bad**: A feature's surface also exports its adapters, so import-linter alone cannot stop an interface from using one. `tests/contract/test_boundaries.py` checks that.
- **Neutral**: Two comments in `broker.ps1` still name `wingbay.elevation.protocol`. They change with the next edit that needs a new broker hash.

### Confirmation

`uv run poe imports` checks the order of the features, the public surfaces, the purity of the rules, and cycles. `tests/contract/test_boundaries.py` checks that the interfaces use no adapter.

## Options Detail

### Role Packages

- **Good**: Nothing moves.
- **Bad**: Each capability stays spread over the role packages, which fails driver 1.

### Workspace Packages

- **Good**: The build itself enforces the dependencies.
- **Bad**: Ten packages to version and build for one app, with no reuse or build time to gain.

## More Information

Where the old modules went:

| Before | Now |
| --- | --- |
| `models.py` | `packages/core/models.py`, `planning/models.py`, `runs/core/models.py`, `shared/text.py`, `shared/exit_codes.py` |
| `exceptions.py` | `errors.py` in each feature (`core/errors.py` in `packages`, `runs`, and `broker`); `AppError` in `shared/errors.py` |
| `relay.py` | `runs/adapters/relay.py`, `runs/adapters/process_tree.py`, `shared/console.py` |
| `config.py`, `paths.py` | `settings/config.py`, `settings/paths.py`; the acknowledgement file in `risks/acknowledgement_file.py`; the atomic write in `shared/files.py` |
| `core/ports.py` | `ports.py` in the feature that needs each port |
| `core/router.py`, `planner.py`, `queue.py`, `selection.py`, `dependencies.py`, `commands.py` | `planning/`; the pin commands in `pins/commands.py`; quoting in `shared/command_line.py` |
| `core/executor.py`, `core/service.py` | `runs/core/` |
| `core/pins.py`, `backend/pins.py` | `pins/models.py`, `pins/winget_pins.py` |
| `core/history.py`, `backend/history.py` | `history/entries.py`, `history/history_file.py` |
| `backend/bridge.py`, `backend/manifest.py` | `packages/adapters/` |
| `backend/winget.py`, `journal.py`, `msi.py`, `processes.py` | `runs/adapters/` |
| `backend/winget_settings.py` | `risks/winget_settings.py` |
| `backend/install.py`, `backend/self_upgrade.py` | `self_upgrade/install.py`, `self_upgrade/upgrade.py` |
| `backend/fake.py` | `demo/world.py` |
| `elevation/protocol.py` | `broker/core/protocol.py` |
| `elevation/launcher.py`, `installation.py`, `win32.py` | `broker/adapters/` |

- **Re-evaluate when**: a feature needs its own release or build, or two features keep changing together.
