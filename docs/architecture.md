---
type: architecture
status: active
authority: informative
criticality: normal
review:
  status: unreviewed
---

# Architecture

Wingbay is a ports-and-adapters Python app with a pure core, two interfaces (CLI and TUI), and two PowerShell child processes: an unelevated bridge for reading WinGet and running user-route items, and an optional elevated broker for administrator items. Dependencies point inward, and import-linter enforces it.

## Layers

| Layer | Modules | Responsibility |
| --- | --- | --- |
| Domain | `wingbay.models` | Value objects: `Package`, `InstallerFacts`, `RouteDecision`, `Privilege`, `Plan`, `PlanItem`, `ItemResult`, `RunSummary`; `DisplayText` sanitizing; WinGet exit-code meanings. |
| Core: ports | `wingbay.core.ports` | Protocols the core needs: `PackageCatalog`, `PackageRunner`, `BrokerGateway`, `BrokerSession`, `RunJournal`; plus `Progress`, `BrokerState`, and `CancelToken`. |
| Core: rules | `wingbay.core.router`, `planner`, `selection`, `queue` | Route each item to user or admin from installer facts; build a validated, ordered, frozen plan; apply the bulk-selection rules; hold the action queue, its per-package rules, and the run order. |
| Core: run | `wingbay.core.executor`, `service`, `commands` | Run a plan serially, opening the broker once when it is ready, and journal each item; `PackageService` is the single use-case API for both interfaces; `WingetCommand` builds the plain `winget` command for an item. |
| Adapters | `wingbay.backend.bridge` | `PowerShellCatalog` and `BridgeRunner` over the bridge process. |
| Adapters | `wingbay.backend.fake` | Synthetic world for `--demo` and tests. |
| Adapters | `wingbay.backend.journal` | `FileJournal`: one folder per run under the logs folder, with `run.log`, one log per item, and WinGet's own log. |
| Adapters | `wingbay.elevation.protocol`, `launcher`, `installation`, `win32` | Broker plan rules and message parsing (pure), the per-run launcher and session, install and hash check, and the Win32 calls. |
| Interfaces | `wingbay.cli`, `wingbay.tui` | Argument parsing, confirmation, output, and exit codes; the Textual screens. |
| Composition root | `wingbay.__main__` | Load settings, build the demo or real backend, and start the CLI or the TUI. |

```mermaid
flowchart TD
    main["__main__<br/>composition root"]
    cli["cli"]
    tui["tui"]
    service["core.service<br/>PackageService"]
    rules["core: router, planner,<br/>selection, queue, executor"]
    ports["core.ports<br/>(protocols)"]
    models["models<br/>(domain)"]
    bridge["backend.bridge"]
    fake["backend.fake"]
    elevation["elevation: launcher,<br/>installation, win32"]
    protocol["elevation.protocol<br/>(pure)"]

    main --> cli
    main --> tui
    main --> bridge
    main --> fake
    main --> elevation
    cli --> service
    tui --> service
    service --> rules
    rules --> ports
    rules --> models
    bridge -. implements .-> ports
    fake -. implements .-> ports
    elevation -. implements .-> ports
    elevation --> protocol
```

The diagram shows the import direction: interfaces and adapters depend on the core, the core depends only on the domain, and only the composition root knows every adapter.

## Import Contracts

`uv run poe imports` runs import-linter with these contracts from `pyproject.toml`. A failing contract fails `uv run poe check`.

| Contract | Type | Rule |
| --- | --- | --- |
| Core depends on nothing outside the domain | forbidden | `wingbay.core` and `wingbay.models` may not import `wingbay.backend`, `wingbay.elevation`, `wingbay.tui`, `wingbay.cli`, `wingbay.config`, `textual`, `subprocess`, or `ctypes`. |
| Broker protocol is pure | forbidden | `wingbay.elevation.protocol` may not import `wingbay.backend`, `wingbay.tui`, `wingbay.elevation.launcher`, `wingbay.elevation.win32`, `wingbay.elevation.installation`, `subprocess`, or `ctypes`. |
| Adapters never import each other or an interface | independence | `wingbay.backend`, `wingbay.tui`, and `wingbay.elevation.launcher` do not import one another. |
| The TUI never imports adapters | forbidden | `wingbay.tui` may not import `wingbay.backend.bridge`, `wingbay.elevation.launcher`, `wingbay.elevation.win32`, or `wingbay.elevation.installation`. |
| No module or package is part of an import cycle | acyclic siblings | Holds for `wingbay` and every package in it, type-checking imports included. TUI screens reach the app through the `AppHost` protocol in `wingbay.tui.host`. |

The rationale is in [ADR-0005](decisions/0005-define-ports-in-core-enforced-by-import-linter.md).

## Child Processes

| Process | Runs as | Started | Transport | Lifetime |
| --- | --- | --- | --- | --- |
| Bridge (`src/wingbay/resources/bridge.ps1`) | The user, unelevated | On first use, by `subprocess` with `CREATE_NO_WINDOW` | JSON lines over stdin and stdout; diagnostics on stderr | The app session; closed with a `quit` request |
| Broker (`%ProgramFiles%\Wingbay\broker.ps1`) | Administrator, elevated | Once per run that has admin items, by `ShellExecuteEx` with the `runas` verb | JSON lines over a per-run named pipe `wingbay-<32 hex>` | One run; exits on pipe close or parent exit, or after 120 s without a plan ([ADR-0021](decisions/0021-keep-the-broker-for-the-whole-run.md)) |

Both run in the in-box Windows PowerShell 5.1 (`powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ...`). The reasons are in [ADR-0001](decisions/0001-use-windows-powershell-5-1-for-bridge-and-broker.md).

### Bridge

The bridge imports the Microsoft.WinGet.Client module (1.28 or later) and serves these requests: `hello`, `list`, `search`, `facts`, and `quit`. It never runs an install. Each request is one JSON object per line with an `id`; each response carries the same `id` and either `ok: true` with a `result` or `ok: false` with an `error`. Lines with an `event` key report progress.

- `hello` returns the bridge protocol version, the PowerShell version, and the module version. `BridgeContract` in `backend/bridge.py` rejects a protocol mismatch or a module older than 1.28.
- `list` and `search` read packages through the module and the COM objects it wraps; `facts` reads installer elevation facts from the same COM objects ([ADR-0002](decisions/0002-read-installer-facts-through-module-com-objects.md)).
Every request has a timeout on the Python side (60 s for `hello`).

### User-Route Runs

`WingetRunner` in `backend/winget.py` runs each user-route item with `winget.exe`, unelevated, using the command Review shows plus `--silent`, `--disable-interactivity`, the agreement flags, and `--log` with a path in the run folder, which WinGet passes only to installers that take a log path ([ADR-0012](decisions/0012-run-user-route-items-with-winget-exe.md)). A reader thread feeds a queue that the relay waits on with a one-second timeout, so it uses no CPU while WinGet is quiet.

`ItemRelay` in `relay.py` follows one winget run on either route: WinGet's console lines, how long each phase took, a line after 15 silent seconds that says what WinGet is waiting for and for how long (`Installer still running after 1m15s, waiting for setup.exe (PID 42)`; console hosts are left out), and the errors, warnings, and installer steps from WinGet's diagnostic log. Those lines start with `WinGet error:`, `WinGet warning:`, or `WinGet log:`; the raw lines, with their level and component tags, stay in the item's log. WinGet writes that log as `WinGet-<time>.log` in its `DiagOutputDir` whatever `--log` says; `WingetLogs` finds the item's log by the command line in its header and the item's start time, and the item log names it.

### Pins

`WingetPins` in `backend/pins.py` reads pins from WinGet's per-user pin store, `pinning.db`, read-only and only when its schema version and columns are the known ones, and changes them with `winget pin add` and `winget pin remove`, unelevated ([ADR-0014](decisions/0014-read-pins-from-the-winget-pin-store.md)). `PinRules` in `core/pins.py` validates every id, source, and range before a command is built. Pins never go through the broker.

### Broker

The broker never listens. The app creates the pipe, launches the broker with the pipe name and its own process id, and waits for the broker to connect. Both sides verify each other before any plan is sent; [security.md](security.md) lists every check.

```mermaid
sequenceDiagram
    participant App as Wingbay app
    participant Broker as Broker (elevated)
    participant Winget as winget.exe
    App->>App: Create per-run pipe, user and SYSTEM only
    App->>Broker: ShellExecuteEx runas (one UAC prompt)
    Broker->>App: Connect, then check parent, session, and owner
    App->>App: Check client pid equals launched pid
    Broker->>App: hello (protocol, sha256)
    App->>App: Check hash against broker.sha256
    App->>Broker: plan (admin items only)
    Broker->>Broker: Validate, intersect sources, freeze
    Broker->>App: accepted (seqs)
    loop Each frozen seq, once
        App->>Broker: run seq
        Broker->>Winget: install, upgrade, or uninstall --exact --id
        Broker->>App: output and progress while winget runs, then result
    end
    App->>Broker: Close pipe
    Broker->>Broker: Exit
```

The sequence shows one run with the broker ready: one UAC prompt, a mutual check, one frozen plan, and each item run once.

## Main Flow

1. `PackageService.installed()` and `pins()` read the installed packages and pins. For the TUI's text filter, `search()` reads the local sources fast and without versions, `search_remote()` then reads the network sources, `versions()` fills the versions in, and `details()` reads the highlighted package's description. All go through core ports.
2. The user queues changes. In the TUI, one grid holds every package ([ADR-0015](decisions/0015-manage-every-package-in-one-grid.md)): `tui.model.GridState` merges installed packages, stale pins, and search results, applies the Type filter and the text filter, and keeps an `ActionQueue` from `core/queue.py`. Each key queues a step (upgrade, install, uninstall, pin, or unpin) for the selected rows; `QueueRules` refuses steps a row does not fit (such as an upgrade past a Blocking or Gating pin without its unpin queued), a new step replaces those it contradicts (one package action and one pin change per package, and no pin with an uninstall), and the queue is checked again after each refresh. The main screen debounces the source search, reads versions and descriptions in workers, and drops results for stale queries and rows. `Selection` applies the bulk rule: select all skips pinned and unknown-version packages.
3. `PackageService.propose()` takes the queue's requests, unpins, and pins; `QueueCheck` rejects contradictions, the service reads elevation facts for the package actions, and `Planner` validates the requests, orders them by the run order of [ADR-0016](decisions/0016-queue-changes-and-run-them-in-a-fixed-order.md) (uninstalls, then installs, then upgrades; `RUN_ORDER` in `models.py` puts unpins before and pins after), routes each with `ElevationRouter` ([ADR-0004](decisions/0004-route-items-by-installer-facts.md)), and freezes the `Plan`. Missing facts never block a plan; those items route as unknown.
4. The interface shows Review: each step in run order with its route, the reason, and the expected UAC prompt count. Route overrides go through `PackageService.revise()`, which keeps the pin changes.
5. After confirmation, `PackageService.run_queue()` removes the queued pins through the `PinStore`, runs the plan with `Executor`, then adds the queued pins; an upgrade whose unpin failed and a pin whose install failed are skipped with the reason. `Executor` runs items one at a time. When the broker is ready and the plan has admin items, it opens one broker session before the first step, pin changes included. If the broker cannot start, the interface is asked first: going back runs nothing (`RunDeclinedError`). If the user continues, or the broker fails later, the remaining admin items run through `WingetRunner`, each with its installer's own prompt, and the summary carries a warning. `BrokerGateway.problem()` finds a refusal early, so Review can show it and ask before the run.
6. Cancelling stops the queue after the current item; remaining items become `skipped`. Interrupting (`Ctrl+C`) also ends the current `winget.exe`, never the installer it started; an item the broker runs cannot be ended from the app, so the app stops waiting for it. The `RunSummary` records each result, pin changes included, failures, and whether a restart is needed.
7. Each run writes to a `RunJournal`: the plan, each item's command, output lines, result, exit-code meaning, and the paths of WinGet's diagnostic log and the installer's log; output lines are timestamped. The broker relays WinGet's output as it arrives (protocol version 3), so admin items log the same detail as user items. The `RunSummary` carries the log folder, item log paths, and the Run screen's timestamped transcript, which Summary keeps on screen.

## Settings

`wingbay.config.SettingsLoader` reads `~\.config\wingbay\config.toml` (or `--config PATH`; folders come from `wingbay.paths.AppPaths`, see [ADR-0011](decisions/0011-keep-user-files-in-xdg-folders.md)) with `tomllib`. Every key is optional; unknown tables or keys raise a `ConfigurationError`, and the app exits with code 1; an unknown theme or default type only warns and falls back to the default. `UiWriter` saves the theme or the default type picked in the TUI by changing that one line. The keys are `routing.unknown`, `ui.theme`, `ui.default_type`, `broker.sources`, and `bridge.module_path`; the root [README](../README.md#settings) shows the example file.

## Closing and Diagnostics

- **Closing:** Python waits for worker threads before it exits, and a WinGet read can take many seconds. `BridgeProcess.close()` therefore ends the bridge at once when the app closes, which ends any read in progress; results that arrive for a closing screen are dropped.
- **Diagnostics:** while the TUI runs, log records go to `wingbay.log` in the logs folder (`AppLog`), because a line on stderr would draw over the screen. Anything the user must know is a message in the interface, never only a log record.
