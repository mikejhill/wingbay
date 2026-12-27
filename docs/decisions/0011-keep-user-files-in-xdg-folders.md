---
type: decision
status: accepted
authority: informative
criticality: low
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0011: Keep User Files in XDG-Style Folders

## Context and Problem Statement

Wingbay keeps a per-user settings file and, from the run logs onward, per-user state. The first release put settings in `%APPDATA%\Wingbay\config.toml`, the Windows convention for roaming application data. The owner keeps other command-line tools' settings under `~\.config`, and wants Wingbay to match. This decision covers where per-user settings and state live; the broker's files stay where [ADR-0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md) puts them.

## Decision Drivers

1. Settings sit next to the user's other command-line tool settings, so they are easy to find, edit, and keep in a dotfiles repository.
2. One documented rule, with an override, rather than a per-platform guess.
3. Existing settings keep working without manual steps.

## Considered Options

1. XDG-style folders in the user profile: `~\.config\wingbay` and `~\.local\state\wingbay`, overridable with `XDG_CONFIG_HOME` and `XDG_STATE_HOME`.
2. Windows known folders: `%APPDATA%\Wingbay` for settings and `%LOCALAPPDATA%\Wingbay` for logs.
3. Both, with the XDG folder winning when it exists.

## Decision Outcome

Chosen option: "XDG-style folders", because it meets drivers 1 and 2 with a single rule, and a one-time move from the old location meets driver 3. Option 3 would leave two places to look for every question about settings.

- Settings: `%XDG_CONFIG_HOME%\wingbay\config.toml`, default `~\.config\wingbay\config.toml`.
- State and logs: `%XDG_STATE_HOME%\wingbay`, default `~\.local\state\wingbay`; logs go in its `logs` folder.
- An `XDG_*` variable holding a relative path is ignored, as the XDG base directory specification requires.
- On start, without `--config`, an existing `%APPDATA%\Wingbay\config.toml` moves to the new settings path when no file is there yet, and Wingbay says so on stderr. An existing new file is never overwritten; the emptied old folder is removed.
- Preferences the user changes in the app, such as the theme, are settings the user would otherwise type there, so they live in the settings file rather than in a second file under the state folder ([ADR-0024](0024-a-settings-page-that-edits-the-settings-file.md) lists them). Only the changed line is rewritten, in one atomic replace that follows links, and a file Wingbay cannot parse or edit safely is left alone.
- `wingbay config path` prints every file and folder Wingbay uses, including the broker's.

### Consequences

- **Good**: Settings live with the user's other tool settings, and one command shows where everything is.
- **Bad**: The folders do not roam with a Windows roaming profile, unlike `%APPDATA%`; per-machine settings are acceptable for a package tool whose packages differ per machine.
- **Neutral**: The broker keeps its files in Program Files and ProgramData, which only administrators can change.

### Confirmation

`tests/unit/test_paths.py` covers the defaults, the overrides, and the move; `tests/unit/test_cli.py` covers `wingbay config path` and the startup message.
