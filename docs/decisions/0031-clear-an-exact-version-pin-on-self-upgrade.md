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

# ADR-0031: Clear an Exact Version Pin on Self-Upgrade

## Context and Problem Statement

`uv tool install wingbay==1.2.3` records the version in uv's receipt (`uv-receipt.toml`), and uv says nothing about it. From then on `uv tool upgrade wingbay`, which `wgb self-upgrade` runs ([ADR-0027](0027-upgrade-wingbay-in-the-same-terminal.md)), prints "Nothing to upgrade" and exits 0. The question is how `wgb self-upgrade` should upgrade such an install.

## Decision Drivers

- `wgb self-upgrade` is an explicit request for the newest version.
- The upgrade runs from the environment it changes, so uv must not rebuild that environment.
- A failed upgrade leaves the install as it was.

## Considered Options

- Remove the pin from uv's receipt, then run `uv tool upgrade wingbay`.
- Run `uv tool install wingbay@latest`, as uv suggests.
- Refuse, and name the command to run by hand.

## Decision Outcome

Chosen option: "Remove the pin from uv's receipt, then run `uv tool upgrade wingbay`", because it keeps the in-place upgrade of ADR-0027. The command says that it removes the pin, and puts the receipt back if uv changes nothing.

Only an exact version (`==1.2.3`) is removed. A range such as `<2` is a deliberate limit, so it stays, and the command names `uv tool install wingbay@latest --force` to run by hand.

### Consequences

- **Good**: Extra packages and the Python version recorded in the receipt are kept.
- **Bad**: Wingbay edits a file whose format uv does not document. If the format changes, no pin is found, and the command names the manual one as for a range.
- **Bad**: A version that was pinned on purpose is also released by `wgb self-upgrade`.

### Confirmation

`tests/unit/test_self_upgrade.py` and `tests/unit/test_install.py` cover the pin, a range, and a failed upgrade. `tests/e2e/test_self_upgrade.py` upgrades a pinned install with the real uv on Windows.

## Pros and Cons of the Options

### Run `uv tool install wingbay@latest`

- **Good**: It is documented, and it clears the pin.
- **Bad**: It drops extra packages and the recorded Python version.
- **Bad**: When uv's default Python is not the one Wingbay runs on, uv rebuilds the environment (checked with uv 0.11.32). Windows does not let it delete the running `python.exe`, which can leave a broken install.

### Refuse, and name the command

- **Good**: It changes nothing of uv's.
- **Bad**: The user asked for an upgrade and has to do it by hand.
