<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/wordmark-dark.svg">
  <img alt="WinGBay" src="docs/brand/wordmark-light.svg" height="72">
</picture>

# WinGBay

[![CI](https://github.com/mikejhill/wingbay/actions/workflows/ci.yml/badge.svg)](https://github.com/mikejhill/wingbay/actions/workflows/ci.yml)
[![CodeQL](https://github.com/mikejhill/wingbay/actions/workflows/codeql.yml/badge.svg)](https://github.com/mikejhill/wingbay/actions/workflows/codeql.yml)
[![Release](https://img.shields.io/github/v/release/mikejhill/wingbay?include_prereleases)](https://github.com/mikejhill/wingbay/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

WinGBay (say "wing bay") is a keyboard-driven terminal app and CLI for bulk WinGet installs, upgrades, and uninstalls on Windows. Pick packages from a list, review exactly what will run and why, then run the whole batch. With the optional elevated broker, a run that needs administrator rights asks for one UAC prompt instead of one per installer.

The command is `wingbay`, with the short alias `wgb`.

> [!IMPORTANT]
> **Security notice: the optional elevated broker.** `wingbay broker install` copies a small PowerShell script into `%ProgramFiles%\WinGBay\` (one UAC prompt). After that, each run that has administrator items starts the broker once, elevated, for that run only.
>
> - **It can:** run `winget install`, `winget upgrade`, or `winget uninstall` with `--exact --id` for the items of the plan you confirmed on Review, from allowlisted sources only (default: `winget`). It writes each command and its result to `%ProgramData%\WinGBay\audit.log`.
> - **It cannot:** take free-form arguments, run anything other than Microsoft's signed `winget.exe`, accept a plan from any process other than the WinGBay process that started it, run an item twice, or stay running after the run (it exits when the pipe closes, the app exits, or after 120 seconds idle).
> - **Without it:** WinGBay still works. Each installer that needs administrator rights shows its own UAC prompt.
>
> Read the [threat model and residual risks](docs/security.md) before you install the broker. Remove it with `wingbay broker uninstall`.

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

WinGBay is not on PyPI. Install it from the GitHub repository or from a wheel attached to a [GitHub release](https://github.com/mikejhill/wingbay/releases).

1. Install from the repository:

   ```powershell
   uv tool install git+https://github.com/mikejhill/wingbay
   ```

   Or install a release wheel. Replace `<version>` with the release version:

   ```powershell
   uv tool install https://github.com/mikejhill/wingbay/releases/download/v<version>/wingbay-<version>-py3-none-any.whl
   ```

2. Try it with synthetic packages. Nothing on the PC changes:

   ```powershell
   wingbay --demo
   ```

3. Check the prerequisites:

   ```powershell
   wingbay doctor
   ```

   Each line starts with `ok` or `FAIL`. The broker line reports `not installed` until you add it; that is not a failure.

4. Start the interactive view:

   ```powershell
   wingbay
   ```

5. Optional: install the elevated broker after reading the [security notice](docs/security.md):

   ```powershell
   wingbay broker install
   ```

## Main Flow

The interactive view is one grid of packages: everything installed, the updates available for it, your pins, and packages found in the sources. It loads in the background. Each row's **State** says what it is: `Upgrade Available`, `Installed`, `Pinned`, `Unknown Version`, or `Not Installed`.

1. Narrow the grid with the **Type** filter: **All**, **Upgrades**, **Installed**, **Pinned**, or **Not Installed**. Press `1` to `5` to pick one, or `Tab` and `Shift+Tab` for the next and previous type. Press `/` to filter by name or ID as you type; `Up` and `Down` move from the filter straight into the grid. When the filter has text, WinGBay also searches the sources for it once you pause typing, or at once when you press `Enter`. The results appear as `Not Installed` rows; WinGBay never lists the whole catalog.
2. Press `Space` to select or deselect the highlighted package. `A` selects all, `N` selects none, and `I` inverts, among the rows shown. Select all and invert skip pinned packages and packages with an unknown installed version (the State column says `Pinned` or `Unknown Version`); select those one at a time with `Space`. Pinned packages still show their update in the Available column, even though WinGet hides it. The Admin column shows whether the row's main action (upgrade, install, or uninstall) needs administrator rights: `Admin`, `User`, `May Prompt` (no elevation data; the installer may ask), or `Unknown`. It fills in shortly after the grid appears.
3. Choose an action. Each one applies to the selected rows its state allows, or to the highlighted row when nothing is selected:
   - `Enter` upgrades rows with an update and installs rows that are not installed. It never uninstalls.
   - `U` upgrades. A package with a Pinning pin can still be upgraded this way; a Blocking or Gating pin refuses until you unpin it with `P`.
   - `+` (or `Insert`) installs, and `-` (or `Delete`) uninstalls.

   With a mixed selection, each row runs only the action it fits, and **Review** names the rows it skips and why. Nothing changes before Review. Review lists every item with its action, version, route (user or admin), and the reason for the route, plus the number of UAC prompts to expect.
4. On Review, adjust routes if needed: `D` moves an admin item to the user route, and `U` or `A` chooses user or admin for items with no elevation data. Review shows the plain `winget` command for the highlighted item; `C` copies it, here and on the grid, so you can run it yourself.
5. Press `Enter` to run. If the plan uninstalls anything, a confirmation names the packages. Focus starts on **No**; `Enter` and `Escape` keep the packages. Only `Y`, or a click on **Yes, Uninstall**, proceeds.
6. While the run is in progress, press `C` to stop after the current item. A running installer is never killed; the remaining items are marked skipped. The log below the items shows each command and WinGet's own output as it runs, with the time on every line, how long each phase took, and a heartbeat naming the installer process while an install is quiet. `L` hides or shows it.
7. **Summary** lists failures with reasons and keeps the whole run log below them; `Tab` moves into it to scroll. Press `Enter` on an item to see its full log: the command, WinGet's output, the exit code and what it means, and WinGet's own log. `O` opens the run's log folder, `C` copies the item's `winget` command, and `R` retries the failed items. A banner says when Windows needs a restart to finish.

### Pins

A pin keeps WinGet from upgrading a package. Press `p` to pin the selected packages, or the highlighted one, and choose:

- **Pinning**: left out of `upgrade --all`; an explicit upgrade still works.
- **Blocking**: never upgraded, not even explicitly, until unpinned.
- **Gating**: upgraded only within a version range, such as `1.2.*`.

On a package that is already pinned, `p` starts from its current pin, so you can change it. `P` removes the pins of the selected packages after a confirmation. The **Pinned** type lists every pin, including pins whose package is no longer installed; the status line shows the highlighted pin's kind and range. Pins are yours: they run `winget pin` without elevation and never go through the broker.

Every run keeps its logs in `~\.local\state\wingbay\logs\<date-time>\` (`%XDG_STATE_HOME%\wingbay\logs` when that variable is set): `run.log` for the whole run, plus one log per item and WinGet's own log next to it. The newest 30 runs are kept.

Press `?` on any screen for its keys, `T` to cycle the dark, light, and black themes, and `Q` to quit.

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
| `wingbay broker status` | Show whether the broker is `not installed`, `ready`, `hash mismatch`, or `unsupported on this system`. |
| `wingbay broker install` | Install or update the broker (one UAC prompt). |
| `wingbay broker uninstall` | Remove the broker (one UAC prompt). The audit log is kept. |
| `wingbay doctor` | Check Windows PowerShell 5.1, the Microsoft.WinGet.Client module, and the broker. |
| `wingbay config path` | Show where the settings file, logs, and broker files are (`--json` for scripts). |

Options for `upgrade`, `install`, and `uninstall`:

| Option | Effect |
| --- | --- |
| `--yes`, `-y` | Run without the confirmation prompt. Required when standard input is not a terminal. |
| `--dry-run` | Print the plan, with routes and the expected UAC prompts, and change nothing. |
| `--json` | Print JSON. With `--dry-run`, prints the plan; otherwise prints the results, with each item's exit code, its meaning, output, log paths, and `winget` command. |
| `--print-winget-commands` | Print the plain `winget` command for each item, to run it yourself. Combine with `--dry-run` to change nothing. In JSON, each item carries `wingetCommand`. |

Global options, given before the command:

| Option | Effect |
| --- | --- |
| `--demo` | Use synthetic packages. Nothing on the PC changes. |
| `--config PATH` | Use this settings file instead of the default. |
| `--log-level LEVEL` | Diagnostics on stderr: `debug`, `info`, `warning` (default), or `error`. |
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

WinGBay reads `~\.config\wingbay\config.toml` when it exists (`%XDG_CONFIG_HOME%\wingbay\config.toml` when that variable is set). Every key is optional; unknown tables and keys are errors, so typos do not pass silently. `wingbay config path` prints where the settings file and logs are.

A settings file in the old location, `%APPDATA%\WinGBay\config.toml`, moves to the new path the first time WinGBay starts, and WinGBay says so.

```toml
# WinGBay settings. Every key is optional.

[routing]
# Where items with no elevation data go: "user", "admin", or "ask".
unknown = "user"

[ui]
# "dark", "light", or "black" (black background for OLED screens).
theme = "dark"

[broker]
# Sources the elevated broker may install from. The broker also enforces
# its own allowlist in %ProgramFiles%\WinGBay\allowlist.json.
sources = ["winget"]

[bridge]
# Path of Microsoft.WinGet.Client.psd1; the newest installed copy when unset.
# module_path = "C:\\path\\to\\Microsoft.WinGet.Client.psd1"
```

## Documentation

- [Documentation index](docs/README.md)
- [Design philosophy](docs/design/philosophy.md) and [UX contract](docs/design/ux-contract.md)
- [Architecture](docs/architecture.md)
- [Security and the elevated broker](docs/security.md)
- [Testing](docs/testing.md) and [releasing](docs/releasing.md)
- [Architecture decisions](docs/decisions/README.md)
- [Brand assets](docs/brand/README.md)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

[MIT](LICENSE)
