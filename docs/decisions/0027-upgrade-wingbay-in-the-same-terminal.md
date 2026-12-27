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

# ADR-0027: Upgrade Wingbay in the Same Terminal

## Context and Problem Statement

[ADR-0020](0020-upgrade-wingbay-from-a-helper-window.md) ran `wingbay self-upgrade` in a second window, because uv cannot replace the launcher (`wgb.exe`) that runs the command. The command returned before the upgrade had started, the result appeared in another window, and that window then offered to open Wingbay, which nobody asked for. When the broker had changed, it only named the command to run. The question is how the command can do the whole upgrade where it was typed and return when it is done. This decision replaces only the self-upgrade part of ADR-0020; its startup and doctor checks stand.

## Decision Drivers

- The command returns when the upgrade is done, and its exit code says whether it worked.
- An upgrade is only an upgrade: it opens no window and no app.
- uv never finds a launcher in use, and Wingbay never closes a window for the user.
- The broker is never installed or updated without a yes.

## Considered Options

- Move the running launchers aside, and upgrade in process.
- Keep the helper script, and run it in the same terminal.
- Keep the helper window, and wait for it.

## Decision Outcome

Chosen option: "Move the running launchers aside, and upgrade in process", because it keeps everything in one terminal with the least code.

- Windows refuses to overwrite or delete a running program, but allows a rename in the same folder. Each launcher is renamed to `<name>.<pid>.old` and a copy takes its place at once, so uv finds a file it can replace and a command exists at every moment. The running one cannot be deleted yet; the next start of the app or the next upgrade deletes it.
- Python runs a launcher as a zip archive and `importlib.metadata` keeps that archive open, which blocks the rename. The upgrade clears that cache first.
- The upgrade still waits for every other Wingbay window, because an open app would load modules of the new version into the old one. It leaves out its own processes: the launcher, the tool's `python.exe`, and itself.
- `uv tool upgrade wingbay` updates the tool's environment in place, so the running `python.exe` is not replaced. Wingbay's modules are, so all code the upgrade needs is loaded before it starts, and later steps run the new `wgb`.
- A launcher that does not match afterwards is copied from the tool's folder, as uv does. `uv tool install wingbay --force` is no longer run from here, because it may rebuild the environment that is in use. It stays the repair to run by hand.
- The new `wgb --version` must run and report a version other than the old one, or the command fails with exit code 1.
- If the new `wgb broker status` reports a hash mismatch, the command asks whether to update the broker now. Enter means yes, and Windows still shows its UAC prompt. Without a terminal it only names the command. It never offers a first install.

### Consequences

- Good, because the command behaves like any other: output in place, then the prompt and an exit code.
- Good, because the upgrade no longer needs a PowerShell script with an execution policy bypass.
- Bad, because one renamed launcher stays in uv's bin folder until the next start.
- Bad, because an upgrade from 0.18.0 or earlier still uses the helper window; the old version runs it.

### Confirmation

`tests/unit/test_self_upgrade.py` covers each outcome. `tests/e2e/test_self_upgrade.py` installs one build with the real uv, runs its `wgb self-upgrade` to a newer build on Windows while another process holds the tool open, and checks the wait, the exit code, and both launchers.

## Pros and Cons of the Options

### Keep the helper script, and run it in the same terminal

- Good, because the program that upgrades is outside the replaced files.
- Bad, because the launcher still has to move aside, so the script adds a second language and no safety.

### Keep the helper window, and wait for it

- Bad, because the launcher that waits is the file uv must replace, and the output stays in another window.

## More Information

ADR-0003 (the broker), ADR-0020 (the launcher checks and the verified repair).
