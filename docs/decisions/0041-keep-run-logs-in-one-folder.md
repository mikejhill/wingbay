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

# ADR-0041: Keep Run Logs in One Folder

## Context and Problem Statement

Each run had a folder, `logs/<date-time>/`. Since [ADR-0037](0037-keep-one-log-per-run.md) it holds one `run.log`, plus one `<seq>-<id>.installer.log` for each installer that writes a log. WinGet's diagnostic log was never in it. Most folders therefore hold a single file, and every one has the same name. Does a run still need a folder? This covers `FileJournal`, the history's log paths, and the `o` key.

## Decision Drivers

- A run's log opens from the logs folder without opening another folder first.
- A log that is copied or shared says which run it is from.
- A run's installer logs are easy to find from its log, and are deleted with it.
- History entries from older versions still open their logs.

## Considered Options

- One folder, with each run's files named by the run.
- One folder, with the installers' logs in an `installers` folder.
- Keep a folder per run.

## Decision Outcome

Chosen option: "One folder, with each run's files named by the run", because only the installers' logs needed the folder, and a shared name groups them as well.

- A run writes `<date-time>.log`, and its installers write `<date-time>.<seq>-<id>.installer.log` beside it. A second run in the same second adds `-1` to the date and time.
- **Run Logs Kept** counts runs, not files. Deleting a run deletes every file with its name. Folders from 0.25.0 and older count as runs and are deleted in the same order, so they disappear without a migration.
- A history entry records `run_log`. An entry with only `run_folder` comes from an older version, and `o` opens that folder.
- `o` shows the run's log selected in its folder, because the folder now holds every run.
- The CLI's JSON adds `runLog`. `logFolder` stays, and is now the folder that holds every run.

### Consequences

- **Good**: The newest run is one file at a known place, and its name says when it ran.
- **Good**: Nothing is moved or renamed on upgrade, so old history entries keep working.
- **Bad**: A run with many installer logs puts that many files in the shared folder.
- **Bad**: A script that took `logFolder` to hold one run now sees every run.

### Confirmation

`tests/unit/test_journal.py` checks the names and that pruning removes whole runs, in both layouts. `tests/unit/test_desktop.py` checks that `o` selects the file, and `test_ux_34_enter_opens_a_kept_log` checks it from History.

## Pros and Cons of the Options

### One folder, with the installers' logs in an `installers` folder

- **Good**: The logs folder lists only runs.
- **Bad**: The logs of one run are in two places, and the failure's reason is often in the installer's.

### Keep a folder per run

- **Good**: Deleting or sending a whole run is one folder.
- **Bad**: Every log is named `run.log`, so a copy does not say which run it is, and opening one takes an extra step.
