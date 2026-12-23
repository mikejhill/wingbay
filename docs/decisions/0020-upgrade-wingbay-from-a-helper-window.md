---
type: decision
status: accepted
authority: informative
criticality: medium
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0020: Upgrade WinGBay From a Helper Window and Check Its Commands

## Context and Problem Statement

A uv tool install keeps the real launchers (`wgb.exe` and `wingbay.exe`) in the tool's environment and copies them to uv's bin folder. Windows does not let uv replace a launcher that a running WinGBay holds open. When `uv tool upgrade wingbay` runs while WinGBay is open, uv upgrades the package, fails to copy a launcher (`os error 32`), and can leave that command missing or stale. Running the upgrade again reports nothing to upgrade, so the user has no sign that a command is broken until it fails. The question is how WinGBay can upgrade itself without this race, and how it notices a broken command. This decision covers `src/wingbay/backend/install.py`, `src/wingbay/resources/self-upgrade.ps1`, `wingbay self-upgrade`, the doctor line, and the startup popup.

## Decision Drivers

- An upgrade never runs while a WinGBay window is open, and WinGBay never stops one for the user.
- The program that upgrades does not run from the files the upgrade replaces.
- What runs is readable: no encoded commands.
- A broken command is noticed without the user running anything, and the message names a repair that is verified to work.
- The check costs little and never blocks startup.
- Other installers (pipx, pip, a source checkout) get the right command instead of a uv upgrade.

## Considered Options

- A helper script in its own window that waits for WinGBay to close.
- Upgrade in process, then ask the user to restart.
- Only document the repair command.

## Decision Outcome

Chosen option: "A helper script in its own window", because it is the only option in which nothing holds a launcher open while uv replaces it.

`wingbay self-upgrade` asks PyPI for the newest version and stops if it is not newer. For a uv tool install, it copies `self-upgrade.ps1` to a new temporary folder and opens it in a new Windows PowerShell window with `-File` and plain arguments; then it exits, so it holds no launcher. The helper waits until no process runs from the tool folder or from a launcher, shows what it is waiting for, and never stops one; Ctrl+C cancels. Then it runs `uv tool upgrade wingbay`, compares each launcher with the tool's own copy by SHA-256, and repairs a mismatch with `uv tool install wingbay --force`. It reports the version, says when the broker needs `wingbay broker install` (it never runs it), and offers to reopen WinGBay. Any failure keeps the window open with the repair command.

At startup and in `wingbay doctor`, WinGBay reads uv's receipt (`uv-receipt.toml`) for the launchers it installed and compares each with the tool's copy. A missing or different launcher is a problem popup (UX-35) and a doctor warning, both naming `uv tool install wingbay --force`. Other kinds of install are not checked.

The repair was verified in an isolated uv tool folder (`UV_TOOL_DIR` and `UV_TOOL_BIN_DIR`): with `wgb.exe` held open, `uv tool upgrade wingbay` failed with `os error 32` and left `wingbay.exe` missing, and a second upgrade reported nothing to upgrade. `uv tool upgrade wingbay --reinstall` did not restore the missing launcher. `uv tool install wingbay --force` restored both, and each matched the tool's copy.

### Consequences

- Good, because the upgrade cannot race a running WinGBay, and the user sees why it waits.
- Good, because a command broken by an earlier upgrade is reported on the next start with a repair that works.
- Bad, because the helper opens a console window; it is the one place WinGBay shows a window it did not have.
- Bad, because the check depends on uv's receipt format; if it changes, the check finds nothing and stays quiet.

### Confirmation

`tests/unit/test_install.py` covers the install kinds, the receipt, missing and stale launchers, version comparison, each self-upgrade outcome, the helper command line, the doctor line, and the startup popups. The helper was run against an isolated uv tool folder for a missing launcher with a busy process and for a stale launcher.

## Pros and Cons of the Options

### Upgrade in process, then ask the user to restart

- Bad, because the running `wgb.exe` is itself one of the launchers uv must replace, so the failure is certain.

### Only document the repair command

- Good, because it adds no code.
- Bad, because the failure is silent: a user who never reads the note keeps a broken command.

## More Information

uv's receipt and bin folder: `uv tool dir` and `uv tool dir --bin`. Related: ADR-0011 (user files) and UX-35 (problem popups).
