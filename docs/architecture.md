---
type: architecture
status: active
authority: informative
criticality: normal
review:
  status: unreviewed
---

# Architecture

Wingbay is a Python app divided by feature, with two interfaces (CLI and TUI) and two PowerShell child processes: an unelevated bridge for reading WinGet, and an optional elevated broker for administrator items. Inside each feature, dependencies point inward: rules and ports know nothing about WinGet, Windows, or the terminal, and adapters implement the ports. import-linter enforces it.

## Packages

| Package | Responsibility |
| --- | --- |
| `packages` | What is installed and what the catalog offers: `Package`, `InstallerFacts`, and the `PackageCatalog` and `DependencyReader` ports. Adapters: the PowerShell bridge (`PowerShellCatalog`) and `winget show` (`WingetShow`). |
| `pins` | Pin kinds, the rules a pin must meet, the `winget pin` commands, and WinGet's pin store (`WingetPins`). |
| `planning` | Queue changes, apply the bulk-selection rules, add missing dependencies, route each item to user or admin, and freeze an ordered `Plan`. `WingetCommand` builds the plain command for an item. No adapters. |
| `history` | One entry per step Wingbay ran, and the file that keeps them. |
| `risks` | WinGet settings that weaken its checks (`WingetSettingsProbe`), and the file of the ones the user accepted. |
| `runs` | Propose a plan and run it: `PackageService` is the one API for both interfaces, `Executor` runs the items. It declares the ports a run needs, the broker's included. Adapters: `winget.exe` and its output relay, the run journal, the check that a package is still installed, Windows Installer, whether a restart is pending, and running processes. |
| `broker` | The elevated broker: plan rules and message parsing (`core/protocol.py`, pure), and the launcher, the installation, and the Win32 calls. Implements the broker ports of `runs`. |
| `settings` | The settings file and the folders Wingbay uses. |
| `self_upgrade` | Check and upgrade Wingbay's own install. |
| `demo` | A synthetic world for `--demo` and tests. |
| `shared` | What two or more features use: `AppError`, `DisplayText` sanitizing, exit-code meanings, command quoting, output decoding, and atomic file writes. |
| `cli`, `tui` | The interfaces: arguments, confirmation, output, and exit codes; the Textual screens. `labels` and `messages` hold the wording both use. |
| `__main__` | The composition root: load settings, build the demo or real backend, and start the CLI or the TUI. |

`packages`, `runs`, and `broker` have `core/` and `adapters/` folders. The other features keep flat modules, with one module per adapter.

```mermaid
flowchart TD
    main["__main__<br/>composition root"]
    delivery["cli, tui"]
    top["broker, demo,<br/>self_upgrade, settings"]
    runs["runs<br/>PackageService, Executor, ports"]
    middle["planning, history, risks"]
    pins["pins"]
    packages["packages"]
    shared["shared"]

    main --> delivery
    delivery --> top
    top --> runs
    runs --> middle
    middle --> pins
    pins --> packages
    packages --> shared
```

The diagram shows the order of the packages: each may import any package below it, never one above or beside it. `broker` sits above `runs` because it implements the ports that `runs` declares.

## Import Contracts

`uv run poe imports` runs import-linter with these contracts from `pyproject.toml`. A failing contract fails `uv run poe check`.

| Contract | Type | Rule |
| --- | --- | --- |
| Features depend only on the features below them | layers | The order in the diagram. Shared code imports no feature, and no feature imports an interface or the composition root. A new package fails until it has a place. |
| Rules and ports never import adapters, delivery, or I/O | forbidden | Rules and ports may not import an adapter module, `textual`, `subprocess`, `ctypes`, `sqlite3`, `urllib`, or `winreg`. |
| A feature is used only through its package (one contract per feature) | protected | Only the feature itself imports its modules; everything else imports from its `__init__.py`. |
| No module or package is part of an import cycle | acyclic siblings | Holds for `wingbay` and every package in it, type-checking imports included. TUI screens reach the app through the `AppHost` protocol in `wingbay.tui.host`. |

A feature's package also exports its adapters, for the composition root. `tests/contract/test_boundaries.py` checks that the CLI and the TUI use none of them.

The rationale is in [ADR-0029](decisions/0029-divide-code-by-feature.md).

## Child Processes

| Process | Runs as | Started | Transport | Lifetime |
| --- | --- | --- | --- | --- |
| Bridge (`src/wingbay/resources/bridge.ps1`) | The user, unelevated | On first use, by `subprocess` with `CREATE_NO_WINDOW` | JSON lines over stdin and stdout; diagnostics on stderr | The app session; closed with a `quit` request |
| Broker (`%ProgramFiles%\Wingbay\broker.ps1`) | Administrator, elevated | Once per run that has admin items, by `ShellExecuteEx` with the `runas` verb | JSON lines over a per-run named pipe `wingbay-<32 hex>` | One run; exits on pipe close or parent exit, or after 120 s without a plan ([ADR-0021](decisions/0021-keep-the-broker-for-the-whole-run.md)) |

Both run in the in-box Windows PowerShell 5.1 (`powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ...`). The reasons are in [ADR-0001](decisions/0001-use-windows-powershell-5-1-for-bridge-and-broker.md).

### Bridge

The bridge imports the Microsoft.WinGet.Client module (1.28 or later) and serves these requests: `hello`, `list`, `search`, `facts`, and `quit`. It never runs an install. Each request is one JSON object per line with an `id`; each response carries the same `id` and either `ok: true` with a `result` or `ok: false` with an `error`. Lines with an `event` key report progress.

- `hello` returns the bridge protocol version, the PowerShell version, and the module version. `BridgeContract` in `packages/adapters/bridge.py` rejects a protocol mismatch or a module older than 1.28.
- `list` and `search` read packages through the module and the COM objects it wraps; `facts` reads installer elevation facts from the same COM objects ([ADR-0002](decisions/0002-read-installer-facts-through-module-com-objects.md)).
Every request has a timeout on the Python side (60 s for `hello`).

### User-Route Runs

`WingetRunner` in `runs/adapters/winget.py` runs each user-route item with `winget.exe`, unelevated, using the command Review shows plus `--silent`, `--disable-interactivity`, the agreement flags, and `--log` with a path beside the run log, which WinGet passes only to installers that take a log path ([ADR-0012](decisions/0012-run-user-route-items-with-winget-exe.md)). A reader thread feeds a queue that the relay waits on with a one-second timeout, so it uses no CPU while WinGet is quiet.

`ItemRelay` in `runs/adapters/relay.py` follows one winget run on either route: WinGet's console lines, how long each phase took, a line after 15 silent seconds that says how long the phase has lasted and which programs WinGet is waiting for (`Installer still running (1m15s): setup.exe, updater.exe x2`; WinGet itself and console hosts are left out), and the errors, warnings, and installer steps from WinGet's diagnostic log. Those lines start with `WinGet error:`, `WinGet warning:`, or `WinGet log:`; the raw lines, with their level and component tags, stay in WinGet's log, which the Log screen shows too. WinGet writes that log as `WinGet-<time>.log` in its `DiagOutputDir` whatever `--log` says; an elevated `winget.exe` writes it to `%TEMP%\WinGet\defaultState` instead. `WingetLogs` looks in both folders and finds the item's log by the command line in its header and the item's start time, and the run log names it.

While the installer runs, `InstallerTail` in `runs/adapters/installer_progress.py` reads the installer's own log as it grows: the `--log` path on the user route, and WinGet's default path (`%TEMP%\WinGet\defaultState\<id>.<version>-<time>.log`) on the admin route. The app reads it unelevated, so the broker plays no part. A Windows Installer log names each action as it starts and ends; the innermost open action is the current step, which replaces the process list in the heartbeat (`Installer still running (3m12s): checking which files are in use for 3m10s`) and shows in the Detail column (UX-43). Windows writes these lines in its display language, so other languages, other installers' logs, and packages that keep no log fall back to when the log last changed or to the process list.

### Pins

`WingetPins` in `pins/winget_pins.py` reads pins from WinGet's per-user pin store, `pinning.db`, read-only and only when its schema version and columns are the known ones, and changes them with `winget pin add` and `winget pin remove`, unelevated ([ADR-0014](decisions/0014-read-pins-from-the-winget-pin-store.md)). `PinRules` in `pins/models.py` validates every id, source, and range before a command is built. Pins never go through the broker.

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

1. `PackageService.installed()` and `pins()` read the installed packages and pins. For the TUI's text filter, `search()` reads the local sources fast and without versions, `search_remote()` then reads the network sources, `versions()` fills the versions in, `details()` reads the highlighted package's description, and `release_history()` reads what each version of an update changed once the details dialog opens. All go through ports.
2. The user queues changes. In the TUI, one grid holds every package ([ADR-0015](decisions/0015-manage-every-package-in-one-grid.md)): `tui.model.GridState` merges installed packages, stale pins, and search results, applies the Type filter and the text filter, and keeps an `ActionQueue` from `planning/queue.py`. Each key queues a step (upgrade, install, uninstall, pin, or unpin) for the selected rows; `QueueRules` refuses steps a row does not fit (such as an upgrade past a Blocking or Gating pin without its unpin queued), a new step replaces those it contradicts (one package action and one pin change per package, and no pin with an uninstall), and the queue is checked again after each refresh. The main screen debounces the source search, reads versions and descriptions in workers, and drops results for stale queries and rows. `Selection` applies the bulk rule: select all skips pinned and unknown-version packages.
3. `PackageService.propose()` takes the queue's requests, unpins, and pins; `QueueCheck` rejects contradictions, the service reads elevation facts for the package actions, and `Planner` validates the requests, orders them by the run order of [ADR-0016](decisions/0016-queue-changes-and-run-them-in-a-fixed-order.md) (uninstalls, then installs, then upgrades; `RUN_ORDER` in `planning/models.py` puts unpins before and pins after), routes each with `ElevationRouter` ([ADR-0004](decisions/0004-route-items-by-installer-facts.md)), and freezes the `Plan`. Missing facts never block a plan; those items route as unknown. The main screen calls `PackageService.prepare()` in the background while the user selects and queues; it makes the same reads, and `RecentReads` and `KnownFacts` in `runs/core/reads.py` keep them for `propose()` ([ADR-0044](decisions/0044-read-ahead-for-review.md)).
4. The interface shows Review: each step in run order with its route, the reason, and the expected UAC prompt count. Route overrides go through `PackageService.revise()`, which keeps the pin changes.
5. After confirmation, `PackageService.run_queue()` removes the queued pins through the `PinStore`, runs the plan with `Executor`, then adds the queued pins; an upgrade whose unpin failed and a pin whose install failed are skipped with the reason. `Executor` runs items one at a time; after each one that WinGet reports as done, `Confirmation` asks WinGet what is installed now and fails the step if the change is not there. When the broker is ready and the plan has admin items, it opens one broker session before the first step, pin changes included. If the broker cannot start, the interface is asked first: going back runs nothing (`RunDeclinedError`). If the user continues, or the broker fails later, the remaining admin items run through `WingetRunner`, each with its installer's own prompt, and the summary carries a warning. `BrokerGateway.problem()` finds a refusal early, so Review can show it and ask before the run.
6. Cancelling stops the queue after the current item; remaining items become `skipped`. Interrupting (`Ctrl+C`) also ends the current `winget.exe`, never the installer it started; for an item the broker runs, the app closes the pipe and the broker ends its `winget.exe` ([ADR-0036](decisions/0036-end-the-brokers-winget-when-the-pipe-closes.md)). The `RunSummary` records each result, pin changes included, failures, and whether a restart is needed.
7. Each run writes one log, `<date-time>.log` in the logs folder, through a `RunJournal` ([ADR-0037](decisions/0037-keep-one-log-per-run.md), [ADR-0041](decisions/0041-keep-run-logs-in-one-folder.md)), each line marked with its item's number and name ([ADR-0045](decisions/0045-mark-run-log-lines-with-the-package-name.md)): the plan, each item's command, output lines, result, exit-code meaning, and the paths of WinGet's diagnostic log and the installer's log; every line is timestamped. The Log and History screens show one item's lines from it. The broker relays WinGet's output as it arrives (protocol version 3), so admin items log the same detail as user items. The `RunSummary` carries the run log's path, the log path per item, and the Run screen's timestamped transcript, which Summary keeps on screen.

## Settings

`wingbay.settings.SettingsLoader` reads `~\.config\wingbay\config.toml` (or `--config PATH`; folders come from `wingbay.settings.AppPaths`, see [ADR-0011](decisions/0011-keep-user-files-in-xdg-folders.md)) with `tomllib`. Every key is optional; unknown tables or keys raise a `ConfigurationError`, and the app exits with code 1; an unknown theme or default type only warns and falls back to the default. `UiWriter` saves the theme or the default type picked in the TUI by changing that one line. The keys are `routing.unknown`, `ui.theme`, `ui.default_type`, `broker.sources`, and `bridge.module_path`; the root [README](../README.md#settings) shows the example file.

## Closing and Diagnostics

- **Closing:** Python waits for worker threads before it exits, and a WinGet read can take many seconds. `BridgeProcess.close()` therefore ends the bridge at once when the app closes, which ends any read in progress, and `PackageService.stop_reads()` keeps reads for Review from starting; results that arrive for a closing screen are dropped.
- **Diagnostics:** while the TUI runs, log records go to `wingbay.log` in the logs folder (`AppLog`), because a line on stderr would draw over the screen. Anything the user must know is a message in the interface, never only a log record.
