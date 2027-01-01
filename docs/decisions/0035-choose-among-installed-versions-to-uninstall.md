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

# ADR-0035: Choose Among Installed Versions to Uninstall

## Context and Problem Statement

Some programs register each version with Windows under its own name, so versions stand side by side. WinGet groups them as one package and refuses to uninstall it without `--version` or `--all-versions` (`0x8A150016`). WinGet's COM API gives one installed version per package, so Wingbay showed one version and sent no version. The question is what an uninstall of such a package removes.

## Decision Drivers

- Nothing is removed that the user has not seen.
- An uninstaller can delete a whole folder, with the user's own files in it.
- The broker's rules stay as they are.

## Considered Options

- Let the user choose the versions.
- Remove every version.
- Only explain the error.

## Decision Outcome

Chosen option: "Let the user choose the versions", because it is the only one that removes what the user meant and nothing else.

- Review reads each uninstall's versions from `winget list`, in the installed scope. The version follows the id in each row, in every display language. When a row is unclear, the uninstall runs as before, without a version.
- The uninstall confirmation lists the versions with none chosen. The CLI takes `--version`, once per version.
- Each chosen version is its own plan step with `--version`. The broker already accepts a version for an uninstall, so `broker.ps1` does not change.
- A step is confirmed by its version, not by the package, which may stay installed in another version.

### Consequences

- **Good**: The user sees every version before one is removed.
- **Good**: A failure of one version does not hide the result of another.
- **Bad**: Review takes one more `winget list` per package to uninstall; four run at once.
- **Bad**: Entries that share one version cannot be told apart. They show once, and a step that removes only one of them fails as still installed.

### Confirmation

`test_an_uninstall_removes_only_the_chosen_version` in `tests/e2e/test_real_packages.py` runs in CI against the real WinGet with two registered versions. The `test_ux_48` tests in `tests/ux/test_ux_contract.py` cover the window.

## Pros and Cons of the Options

### Remove every version

- **Good**: One answer, and `--all-versions` does it in one command.
- **Bad**: It removes versions the user may want to keep.
- **Bad**: The broker would have to accept a new flag.

### Only explain the error

- **Good**: It is the smallest change.
- **Bad**: The user has to leave Wingbay to remove the package.
