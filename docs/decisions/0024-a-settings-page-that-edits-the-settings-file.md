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

# ADR-0024: A Settings Page That Edits the Settings File

## Context and Problem Statement

Only two preferences could be changed in the app, each by a shortcut (`t` for the theme, `s` for the starting type). Everything else meant editing `config.toml` by hand, and the broker could only be installed or removed from the CLI. Users asked for a settings page, with the broker's settings on it. This decision covers `src/wingbay/tui/screens/settings.py`, `SettingsWriter` in `src/wingbay/config.py`, and the new `[logs] keep` key.

## Decision Drivers

- The settings file stays the one source of truth, and a hand-edited file is never damaged.
- Nothing the user sets in the app can widen what the elevated broker accepts (ADR-0003).
- Installing the broker from the app explains it and asks first, as the CLI's security notice does, and the UAC prompt shows a readable command (ADR-0003).
- Each row says when its change takes effect.

## Considered Options

- A Settings page that edits `config.toml` line by line and checks the result before writing.
- A Settings page with its own state file next to `config.toml`.
- Keep the shortcuts and document the file.

## Decision Outcome

Chosen option: "A Settings page that edits `config.toml` line by line", because it keeps one file, keeps the user's comments and layout, and reuses the check `UiWriter` already made.

- `,` on the grid opens it. Rows: Theme, Start On, Unknown Elevation Runs As, History Entries Kept, Run Logs Kept (new `[logs] keep`, 1 to 1000, default 30), Accepted Warnings, Broker, Broker Sources, the broker's actions, and Wingbay's files.
- `SettingsWriter` changes only the key's own line, or adds the key or table. It parses the result and saves only when the result means the old settings plus that one change; otherwise it refuses with the reason. A file that is not valid settings is never rewritten. Writes go through a temporary file and a rename.
- The theme and the route apply at once; the rest at the next start. Each row's note says which.
- Accepted Warnings lists the risky WinGet settings already accepted (ADR-0018); `Enter` deletes `acknowledged.json`, so each warning shows again.
- Broker Sources is read-only. The broker never reads `config.toml`; it checks every source against its own `%ProgramFiles%\Wingbay\allowlist.json` (only `winget` when that file is absent), so the setting can only narrow what it runs.
- Install, Update, and Remove Broker open a dialog that says what happens, what the broker can and cannot do, and that Windows will show one UAC prompt for Windows PowerShell running `install-broker.ps1`. Focus starts on Go Back; only `y` or a click goes on. The install runs `BrokerInstallation.install`, the same code as `wingbay broker install`.
- Not done: a remembered route per package. Routes come from each installer's facts at plan time, and Review already lets a step's route change with its reason shown. A stored override would outlive the facts it was chosen for, such as a new installer type in a later version.

### Consequences

- Good, because every preference the app reads can be changed in the app, and the file stays readable and hand-editable.
- Good, because the broker can be installed without the CLI, behind the same explanation.
- Bad, because a key written in a form the line editor does not handle (an inline table, a dotted key) cannot be changed from the page; the page says to change it in the file.
- Bad, because History Entries Kept and Run Logs Kept apply only from the next start.

### Confirmation

UX-40 in `docs/design/ux-contract.md` and its tests in `tests/ux/test_ux_contract.py`; `tests/unit/test_config.py` covers the writer and `[logs] keep`.

## Pros and Cons of the Options

### A separate state file

- Good, because the app could write it freely.
- Bad, because two files could disagree, and a value set by hand in `config.toml` would be overridden without notice.

### Keep the shortcuts and document the file

- Bad, because most settings and the broker stay out of reach in the app.

## More Information

ADR-0003 (the broker), ADR-0018 (risky WinGet settings), UX-13, UX-40.
