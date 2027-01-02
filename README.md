<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/mikejhill/wingbay/main/docs/brand/wordmark-dark.svg">
  <img alt="Wingbay" src="https://raw.githubusercontent.com/mikejhill/wingbay/main/docs/brand/wordmark-light.svg" height="72">
</picture>

# Wingbay

[![CI](https://github.com/mikejhill/wingbay/actions/workflows/ci.yml/badge.svg)](https://github.com/mikejhill/wingbay/actions/workflows/ci.yml)
[![CodeQL](https://github.com/mikejhill/wingbay/actions/workflows/codeql.yml/badge.svg)](https://github.com/mikejhill/wingbay/actions/workflows/codeql.yml)
[![Release workflow](https://github.com/mikejhill/wingbay/actions/workflows/release.yml/badge.svg)](https://github.com/mikejhill/wingbay/actions/workflows/release.yml)
[![Release](https://img.shields.io/github/v/release/mikejhill/wingbay?include_prereleases)](https://github.com/mikejhill/wingbay/releases)
[![PyPI](https://img.shields.io/pypi/v/wingbay)](https://pypi.org/project/wingbay/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/mikejhill/wingbay/blob/main/LICENSE)

Wingbay (say "wing bay") is a keyboard-driven terminal app and CLI for bulk WinGet installs, upgrades, and uninstalls on Windows. Pick packages from a list, review exactly what will run and why, then run the whole batch. With the optional elevated broker, a run that needs administrator rights asks for one UAC prompt instead of one per installer.

The command is `wingbay`, with the short alias `wgb`. The name joins WinGet and a loading bay: the dock where packages line up and leave in one batch.

> [!IMPORTANT]
> **Security notice: the optional elevated broker.** `wingbay broker install` copies a small PowerShell script into `%ProgramFiles%\Wingbay\` (one UAC prompt). After that, each run that has administrator items starts the broker once, elevated, for that run only.
>
> - **It can:** run `winget install`, `winget upgrade`, or `winget uninstall` with `--exact --id` for the items of the plan you confirmed on Review, from allowlisted sources only (default: `winget`). It writes each command and its result to `%ProgramData%\Wingbay\audit.log`.
> - **It cannot:** take free-form arguments, run anything other than Microsoft's signed `winget.exe`, accept a plan from any process other than the Wingbay process that started it, run an item twice, or stay running after the run (it exits when the pipe closes or the app exits, or when no plan arrives within 120 seconds).
> - **Without it:** Wingbay still works. Each installer that needs administrator rights shows its own UAC prompt.
>
> Read the [threat model and residual risks](https://github.com/mikejhill/wingbay/blob/main/docs/security.md) before you install the broker. Remove it with `wingbay broker uninstall`.

## Risks and Your Responsibility

Read this before your first run. Wingbay shows the same notice once, in the app and in the CLI.

- **Installers are third-party code.** Wingbay runs the installers of the packages you pick. They come from the package publishers, not from Wingbay, and some run as administrator, so they can change anything on the PC. Wingbay cannot see or undo what an installer does.
- **Running a step accepts agreements for you.** Each install and upgrade passes `--accept-package-agreements` and `--accept-source-agreements` to WinGet, so it accepts that package's license terms and its source's agreements without asking. **Details** (`d`) shows a package's license and its link when the source lists them. `--yes` in the CLI accepts the notice and these agreements.
- **No warranty.** Wingbay is provided as is, without warranty of any kind, under the [MIT License](https://github.com/mikejhill/wingbay/blob/main/LICENSE). Back up what matters, or create a restore point, before a large run.
- **Not Microsoft.** Wingbay is not affiliated with or endorsed by Microsoft.

## Requirements

- Windows 10 or Windows 11.
- WinGet, from the App Installer package.
- Windows PowerShell 5.1. It is part of Windows; PowerShell 7 is not used.
- The Microsoft.WinGet.Client PowerShell module, version 1.28 or later:

  ```powershell
  Install-Module Microsoft.WinGet.Client -Scope CurrentUser
  ```

- Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

## Quick Start

Wingbay is published on [PyPI](https://pypi.org/project/wingbay/).

1. Install it as a tool with uv (or `pipx install wingbay`):

   ```powershell
   uv tool install wingbay
   ```

   Upgrade later with `wgb self-upgrade`: it waits for other Wingbay windows to close, upgrades in the same terminal, and returns when it is done. If the new version changed the elevated broker and you have it installed, it offers to update the broker too (one UAC prompt). A uv upgrade run while Wingbay is open can leave a command missing; Wingbay reports that at startup and in `wingbay doctor`, and `uv tool install wingbay --force` repairs it with Wingbay closed. To try unreleased changes, install from the repository: `uv tool install git+https://github.com/mikejhill/wingbay`.

2. Try it with synthetic packages. Nothing on the PC changes:

   ```powershell
   wingbay --demo
   ```

3. Check the prerequisites:

   ```powershell
   wingbay doctor
   ```

   Each line starts with `OK`, `WARN`, or `FAIL`. The broker line reports `not installed` until you add it; that is not a failure.

4. Start the interactive view:

   ```powershell
   wingbay
   ```

5. Optional: install the elevated broker after reading the [security notice](https://github.com/mikejhill/wingbay/blob/main/docs/security.md):

   ```powershell
   wingbay broker install
   ```

## Main Flow

The interactive view is one grid of packages: everything installed, the updates available for it, your pins, and packages found in the sources. It loads in the background. Each row's **State** says what it is: `Upgrade Available`, `Installed`, `Pinned`, `Unknown Version`, `Available` (found by a search, not installed), or `Pin Only` (WinGet keeps a pin for a package that is not installed). Under the grid, one line describes the highlighted package, with its publisher; press `d` for its full description, publisher, download site, homepage, license, and release notes. For an update, the notes cover every version since yours.

To judge whether a package is the real one, compare the publisher with **Download** in its details. The publisher is only what the package's manifest says, and WinGet does not verify it. The download site is where WinGet gets the installer, such as `awscli.amazonaws.com`, or the account on a site that hosts anyone's files, such as `github.com/contoso/viewer`.

You build a queue of changes across any packages, review it, then run it all at once.

1. Narrow the grid with the **Type** filter bar at the bottom: `1 Installed`, `2 Upgrades`, `3 Pinned`, `4 Available`, and `5 All`, each with its row count. Available lists packages you do not have, and All lists installed and available ones together; both need filter text, and without it show only what you queued. The right end of the bar always shows how many packages are selected and changes queued. Press `1` to `5` or click one, or press `Left` and `Right` (or `Shift+Tab` and `Tab`, also from the filter) for the previous and next type. `j` and `k` move down and up the rows, like the arrow keys, and `g` and `G` (Shift+G) go to the top and bottom; `R` (Shift+R) refreshes the list; `Shift+Left` and `Shift+Right` scroll a grid wider than the terminal. Press `/` to filter by name or ID as you type; `Up` and `Down` move from the filter straight into the grid. Each type keeps its own filter text and cursor, so a search on Available does not narrow Installed. On Available and All, Wingbay also searches the sources for the text once you pause typing, or at once when you press `Enter`. Rows from the local sources appear first and their versions fill in a moment later; the Microsoft Store source adds its rows after that. Wingbay never lists the whole catalog. The list has focus from the start, even while it loads. **Start On** in Settings (`,`) picks the type Wingbay starts on.
2. Press `x` to select or deselect the highlighted package; `a` selects all and `n` selects none, among the rows shown; `A` (Shift+A) selects every shown row, pinned ones too. `a` skips pinned packages and packages with an unknown installed version (the State column says `Pinned` or `Unknown Version`); select those one at a time with `x`. Pinned packages still show their update in the Available column, even though WinGet hides it. The Admin column shows whether the row's main action (upgrade, install, or uninstall) needs administrator rights: `Admin`, `User`, `May Prompt` (no elevation data; the installer may ask), or `Unknown`. It fills in shortly after the grid appears.
3. Queue changes. Each key queues a step for the selected rows, or the highlighted row when nothing is selected, and then clears the selection:
   - `u` upgrade, `i` install, `r` uninstall (remove).
   - `p` pin, or unpin pinned rows; `P` (Shift+P) opens the pin options, to pick or change the kind.

   Rows a step does not fit are skipped with a note that says why. A package takes one install, upgrade, or uninstall and one pin or unpin, and a package being uninstalled keeps no pin, so a new step replaces any queued step it contradicts. Upgrading or uninstalling a pinned package asks first, once for the whole selection. A package with a Pinning pin can be upgraded; a Blocking or Gating pin refuses the upgrade unless you also queue its unpin. The **Queue** column shows each row's steps, such as `Unpin, Upgrade`. When every selected row already has a step, its key dequeues it; `z` dequeues everything for the selected or highlighted rows.
4. Press `Enter` to open **Review**. It lists every queued step in the order it runs: unpins, uninstalls, installs, upgrades, then pins ([ADR-0016](https://github.com/mikejhill/wingbay/blob/main/docs/decisions/0016-queue-changes-and-run-them-in-a-fixed-order.md) explains why), each with its version, route (user or admin), and the reason for the route, plus the number of UAC prompts to expect. Nothing changes before Review, and `Escape` or `q` goes back to the grid with the queue kept. Adjust routes if needed: `u` runs the highlighted step as the user, `a` runs it as administrator, and `d` goes back to the route Wingbay picked. An installer that only supports one route says so instead. Review shows the plain `winget` command for the highlighted step; `c` copies it, here and on the grid, so you can run it yourself.
5. Press `Enter` to run. If the broker is installed but cannot run the administrator steps, Wingbay says so before any step runs, with the reason and the fix, and asks whether to go back or to continue with one UAC prompt per step. If the queue uninstalls anything, a confirmation names the packages. When a package has several versions installed, the confirmation lists them and you choose which to remove with `x`. Otherwise focus starts on **No**; `Enter` and `Escape` keep the packages. Only a click on **Yes, Uninstall**, or moving to it and pressing `Enter`, proceeds. In every dialog, `Left`, `Right`, and `Tab` move between the buttons.
6. While the run is in progress, press `c` to stop after the current item. `Ctrl+C` stops sooner: it ends the current `winget` command, administrator steps included, and skips the rest. Wingbay never kills an installer, so one that has already started may still finish. `Ctrl+C` twice within two seconds quits Wingbay from anywhere; when text is selected, `Ctrl+C` copies it instead. Steps that did not start are marked skipped. If an unpin fails, that package's upgrade is skipped; if an install fails, its pin is skipped. The log below the steps shows each command and WinGet's own output as it runs, with the time on every line, how long each phase took, and, while an install is quiet, what the installer says it is doing, or the process WinGet waits for when it does not say. `m` gives the log the whole screen and back, and `l` hides or shows it. The log file is written as the run goes, so you can follow it in another program: its path is on the log's border, `p` copies the path, and `o` shows the file in its folder. New lines scroll into view only while the log is at its end: scroll up to read in peace, and press `End` to follow again.
7. **Summary** lists every step's result, pins included, and keeps the whole run log below them; `Tab` moves into it to scroll. Press `Enter` on an item to see its full log: the command, WinGet's output, the exit code and what it means, and WinGet's own log. `o` shows the run's log file in its folder, `c` copies the step's `winget` command, and `r` retries the failed installs, upgrades, and uninstalls. A banner says when Windows needs a restart to finish. `Escape` or `q` goes back to the grid; the queue is empty after a run. `q` leaves every page opened over the grid in the same way, but it never clears a filter, answers a dialog, or quits.

### Pins

A pin keeps WinGet from upgrading a package. Press `p` to queue a Pinning pin for the selected packages, or the highlighted one. Press `P` (Shift+P) to pick the kind; the dialog shows what each does:

- **Pinning**: skipped by upgrade all; an explicit upgrade still works.
- **Blocking**: never upgraded, not even explicitly, until unpinned.
- **Gating**: upgraded only within a version range, such as `1.2.*`.

On packages that are already pinned, `p` queues an unpin, and `P` opens the same dialog, where picking a kind changes the pin (the current kind is marked). Pins run last and unpins first, so a queued unpin lets an upgrade in the same run proceed. The **Pinned** type lists every pin, including stale pins (`Pin Only`), whose only step is an unpin; the line under the grid shows the highlighted pin's kind and range. Pins are yours: they run `winget pin` without elevation and never go through the broker.

Every run keeps one log file, `~\.local\state\wingbay\logs\<date-time>.log` (in `%XDG_STATE_HOME%\wingbay\logs` when that variable is set). It holds the whole run, with each line marked with its step's number and package (`[2 Contoso Tool]`). An installer that writes its own log gets a separate file next to it that starts with the same date and time, and the run log names WinGet's own log, which WinGet keeps in its own folder. The newest 30 runs are kept; **Run Logs Kept** in Settings changes that.

Press `h` on the grid for **History**: every install, upgrade, uninstall, and pin change Wingbay made, newest first, with its versions, route, result, and how long it took. `/` filters it, and `Enter` opens a step's log while Wingbay still keeps it. The history lives in `~\.local\state\wingbay\history.jsonl` (`%XDG_STATE_HOME%\wingbay` when set) and is kept forever unless `[history] keep` in the settings file caps it; `wingbay history` prints it, and `--json` prints one JSON object per line. Administrator steps that went through the broker are also in the broker's own audit log, `%ProgramData%\Wingbay\audit.log`.

A queue key on one row says nothing, since the Queue column shows the change. Other results, such as a bulk change and what it skipped, show on one line above the key bar until your next key. Popups appear only for problems. They wait in order (`1 of 3`) and stay until you dismiss them with a click or `Escape`; while one shows, `Escape` only dismisses it. Each is also written to `wingbay.log` in the logs folder (`wingbay config path` shows it), so a dismissed error stays findable.

Press `?` on any screen for its keys, `t` to cycle the dark, light, and black themes (Wingbay remembers your choice in the [settings file](#settings)), and `Ctrl+C` twice to quit.

## CLI Reference

Run `wingbay` with no command for the interactive view. Commands that change packages print the plan first and ask to confirm.

| Command | What it does |
| --- | --- |
| `wingbay list [--upgradable] [--json]` | List installed packages, or only those with an update. |
| `wingbay search QUERY [--json]` | Search the configured sources. |
| `wingbay upgrade ID [ID ...]` | Upgrade packages by exact id. |
| `wingbay upgrade --all` | Upgrade every upgradable package that is not pinned and has a known version. |
| `wingbay install ID [ID ...]` | Install packages by exact id. |
| `wingbay uninstall ID [ID ...] --confirm-uninstall` | Uninstall packages by exact id. Without `--confirm-uninstall` it changes nothing and exits with code 4. |
| `wingbay uninstall ID --version VERSION --confirm-uninstall` | Uninstall one installed version of a package that has several; repeat `--version` for more. Without it, Wingbay lists the versions and changes nothing. |
| `wingbay broker status` | Show whether the broker is `not installed`, `ready`, `hash mismatch`, or `unsupported on this system`. |
| `wingbay broker install` | Install or update the broker (one UAC prompt). |
| `wingbay broker uninstall` | Remove the broker (one UAC prompt). The audit log is kept. |
| `wingbay doctor` | Check Windows PowerShell 5.1, the Microsoft.WinGet.Client module, the broker, WinGet settings, and Wingbay's own commands. |
| `wingbay self-upgrade` | Upgrade Wingbay itself once every other Wingbay window has closed, and offer to update an outdated broker; for pipx, pip, or a source checkout, print the command to run. |
| `wingbay history [WORDS] [-n N] [--json]` | Show the changes Wingbay made, newest first; words filter them, `-n 0` shows all. |
| `wingbay config path` | Show where the settings file, history, logs, and broker files are (`--json` for scripts). |

Options for `upgrade`, `install`, and `uninstall`:

| Option | Effect |
| --- | --- |
| `--yes`, `-y` | Run without the confirmation prompt. Required when standard input is not a terminal. It also accepts the one-time notice above and the package and source agreements that WinGet is told to accept. |
| `--dry-run` | Print the plan, with routes and the expected UAC prompts, and change nothing. |
| `--json` | Print JSON. With `--dry-run`, prints the plan; otherwise prints the results, with each item's exit code, its meaning, output, log paths, and `winget` command. |
| `--print-winget-commands` | Print the plain `winget` command for each item, to run it yourself. Combine with `--dry-run` to change nothing. In JSON, each item carries `wingetCommand`. |

Global options, given before the command:

| Option | Effect |
| --- | --- |
| `--demo` | Use synthetic packages. Nothing on the PC changes. |
| `--config PATH` | Use this settings file instead of the default. |
| `--log-level LEVEL` | Diagnostics: `debug`, `info`, `warning` (default), or `error`. Commands write them to stderr; the app writes them to `wingbay.log` in the logs folder. |
| `--version` | Print the version and exit. |

Example: preview, then run, an upgrade of two synthetic packages:

```powershell
wingbay upgrade Contoso.Editor Fabrikam.Backup --dry-run
wingbay upgrade Contoso.Editor Fabrikam.Backup --yes
```

### Exit Codes

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 1 | Error: settings, WinGet, the bridge, or the broker failed, or a `doctor` check failed. |
| 2 | Usage error: unknown command or invalid arguments. |
| 3 | The run finished, and some items failed or were skipped. |
| 4 | Confirmation required: add `--confirm-uninstall`, add `--yes`, or answer `y` at the prompt. Nothing changed. |
| 130 | Interrupted with Ctrl+C. |

## Settings

Wingbay reads `~\.config\wingbay\config.toml` when it exists (`%XDG_CONFIG_HOME%\wingbay\config.toml` when that variable is set). Every key is optional; unknown tables and keys are errors, so typos do not pass silently. Press `,` on the grid for the **Settings** page: the theme, the type Wingbay starts on, where steps with no elevation data run, how many history entries and run logs are kept, the warnings you accepted (`Enter` forgets them), the broker, and where Wingbay keeps its files. `Enter` or `Right` picks the next value and `Left` the previous one; the theme and the route apply at once, the rest at the next start. `t` still saves the theme from anywhere. Each change creates the file if needed and changes only its own line, so your comments and other settings stay; a file that is not valid settings is never rewritten, and the page says why the change was not saved.

The **Broker** rows show whether the broker is installed (`Ready`, `Not Installed`, `Outdated`, or `Unavailable`), what it can and cannot do, and the sources Wingbay sends it. **Install Broker**, **Update Broker**, and **Remove Broker** explain what happens first and start on **Go Back**; only a click on the other button, or moving to it and pressing `Enter`, goes on, and Windows then shows one UAC prompt for Windows PowerShell running Wingbay's `install-broker.ps1`. The broker never reads the settings file: it checks every source against its own `%ProgramFiles%\Wingbay\allowlist.json`, so `[broker] sources` can only narrow what it runs. An unknown theme or type falls back to the default with a warning. `wingbay config path` prints where the settings file and logs are.

A settings file in the old location, `%APPDATA%\Wingbay\config.toml`, moves to the new path the first time Wingbay starts, and Wingbay says so.

```toml
# Wingbay settings. Every key is optional.

[routing]
# Where items with no elevation data go: "user", "admin", or "ask".
unknown = "user"

[ui]
# "dark", "light", or "black" (black background for OLED screens).
theme = "dark"
# The type the package list starts on: "installed", "upgrades", "pinned",
# "available", or "all".
default_type = "installed"

[broker]
# Sources the elevated broker may install from. The broker also enforces
# its own allowlist in %ProgramFiles%\Wingbay\allowlist.json.
sources = ["winget"]

[bridge]
# Path of Microsoft.WinGet.Client.psd1; the newest installed copy when unset.
# module_path = "C:\\path\\to\\Microsoft.WinGet.Client.psd1"

[history]
# How many entries the history keeps; 0 keeps every one.
keep = 0

[logs]
# How many runs keep their logs, 1 to 1000; older ones are deleted.
keep = 30
```

## Documentation

- [Documentation index](https://github.com/mikejhill/wingbay/blob/main/docs/README.md)
- [Design philosophy](https://github.com/mikejhill/wingbay/blob/main/docs/design/philosophy.md) and [UX contract](https://github.com/mikejhill/wingbay/blob/main/docs/design/ux-contract.md)
- [Architecture](https://github.com/mikejhill/wingbay/blob/main/docs/architecture.md)
- [Security and the elevated broker](https://github.com/mikejhill/wingbay/blob/main/docs/security.md)
- [Testing](https://github.com/mikejhill/wingbay/blob/main/docs/testing.md) and [releasing](https://github.com/mikejhill/wingbay/blob/main/docs/releasing.md)
- [Architecture decisions](https://github.com/mikejhill/wingbay/blob/main/docs/decisions/README.md)
- [Brand assets](https://github.com/mikejhill/wingbay/blob/main/docs/brand/README.md)
- [Contributing](https://github.com/mikejhill/wingbay/blob/main/CONTRIBUTING.md) and [security policy](https://github.com/mikejhill/wingbay/blob/main/SECURITY.md)

## License

[MIT](https://github.com/mikejhill/wingbay/blob/main/LICENSE)
