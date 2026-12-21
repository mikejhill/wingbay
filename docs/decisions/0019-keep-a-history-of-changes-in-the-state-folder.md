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

# ADR-0019: Keep a History of Changes in the State Folder

## Context and Problem Statement

Up to 0.9.0 the only record of what WinGBay changed was the run log folder, and WinGBay keeps only the newest 30 runs. A user who wants to know when a package was upgraded, from which version, and whether it failed, has to open log folders one by one, and older runs are gone. The broker's audit log (`%ProgramData%\WinGBay\audit.log`) covers only administrator steps that went through the broker. The question is where WinGBay keeps a lasting record of every step it ran, in what format, and for how long. This decision covers `src/wingbay/core/history.py`, `src/wingbay/backend/history.py`, the History screen, and `wingbay history`.

## Decision Drivers

- Every install, upgrade, uninstall, pin, and unpin is recorded, failures included, whichever route ran it.
- The record outlives the 30 run log folders.
- The file follows ADR-0011's XDG-style folders, so it is where the user looks for it.
- A crash or a full disk during a run never loses a run's results or stops the run.
- Other tools can read it without WinGBay.

## Considered Options

1. One JSON Lines file in the state folder, appended after each run.
2. A SQLite database in the state folder.
3. A file in the settings folder (`~/.config/wingbay/`).
4. Only the run log folders, kept longer.

## Decision Outcome

Chosen option: 1, JSON Lines in `$XDG_STATE_HOME/wingbay/history.jsonl` (by default `~/.local/state/wingbay/history.jsonl`). XDG puts data that a program produces and that should survive a restart, such as history, in the state folder; the settings folder is for what the user chooses. JSON Lines is append-only, readable with any text tool, and a torn last line costs one entry.

- After each run, the service appends one line per step: time, action, package ID and name, versions from and to, route (`user`, `admin`, `broker`, or `pins`), result, exit code, message, duration, the item log path, and the run folder. Each line carries `"v": 1`; a reader skips lines it cannot read or of a newer version.
- An append that fails adds a warning to the run summary; the run's result does not change.
- The history is kept forever by default. `[history] keep` in `config.toml` caps it at that many entries, trimmed by an atomic rewrite.
- The broker's audit log stays where it is and is not merged: it is written by an elevated process into a folder the user cannot write, which is what makes it trustworthy. The README and the History screen point to it.
- The History screen (`h`) lists entries newest first, filters as you type, and opens an entry's item log while WinGBay still keeps it. `wingbay history` prints the same, and `--json` prints one object per line.

### Consequences

- Good, because every step's outcome is kept past the 30 run folders, in a file other tools can read.
- Good, because the file is in the folder XDG names for this kind of data, next to the run logs.
- Bad, because the file grows without bound unless the user sets `keep`; at about 300 bytes a line, ten thousand steps take 3 MB.
- Bad, because an entry's item log disappears with its run folder, so old entries keep their summary but not their full log.

### Confirmation

`tests/unit/test_history.py` checks the path, the file round trip, skipped lines, trimming, and what a run records; `tests/ux/test_ux_contract.py::test_ux_34_*` checks the History screen.

## Pros and Cons of the Options

### SQLite

- Good, because it supports queries and indexes.
- Bad, because the user cannot read it without a tool, and a schema change needs a migration.

### The settings folder

- Bad, because XDG keeps the settings folder for what the user sets; tools that back up or sync settings would carry a growing log.

### Longer-kept run folders

- Bad, because the folders hold full WinGet logs, which are large, and finding one package's history means reading every folder.

## More Information

- [ADR-0011](0011-keep-user-files-in-xdg-folders.md) chose the XDG-style folders.
- [XDG Base Directory Specification](https://specifications.freedesktop.org/basedir-spec/latest/) defines `XDG_STATE_HOME`.
