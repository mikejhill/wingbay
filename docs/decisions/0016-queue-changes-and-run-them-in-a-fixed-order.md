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

# ADR-0016: Queue Changes and Run Them in a Fixed Order

## Context and Problem Statement

In the one-grid design of [ADR-0015](0015-manage-every-package-in-one-grid.md), each action key opened Review at once for the rows that key applied to, and pins changed right away from a dialog. Bulk work across actions took several trips: upgrade some packages, come back, uninstall others, come back, and pin a third set outside Review. The user asked for the keys to queue changes instead: upgrade, install, uninstall, pin, and unpin build one queue across any packages, Space, `a`, and `n` pick the rows a key applies to, and Enter shows the whole queue before anything runs. A queue that mixes pins with package actions needs one run order, and the order decides whether a run succeeds: a Blocking pin refuses an upgrade, and a pin set before an upgrade blocks it. This decision covers `src/wingbay/planning/queue.py`, the run order in `src/wingbay/planning/models.py` and `src/wingbay/planning/planner.py`, `PackageService.propose` and `PackageService.run_queue` in `src/wingbay/runs/core/service.py`, and the grid, Review, Run, and Summary screens.

## Decision Drivers

- Every queued change is reviewed before anything runs (UX-02), and an uninstall still needs its red, default-No confirmation (UX-03).
- One run order applies to every queue, so the user never has to order steps by hand and Review shows exactly what runs when.
- A queued upgrade must not fail because of a pin the same queue removes, and a pin the queue adds must not block an upgrade the queue also runs.
- The single-UAC broker plan of [ADR-0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md) and the routing of [ADR-0004](0004-route-items-by-installer-facts.md) keep working unchanged: pins never go through the broker ([ADR-0014](0014-read-pins-from-the-winget-pin-store.md)).
- Contradictions are resolved when they are queued, rather than discovered mid-run.

## Considered Options

1. Unpin, uninstall, install, upgrade, then pin.
2. Unpin, pin, uninstall, install, then upgrade (pins before package actions).
3. Run the queue in the order the user queued it.
4. Per package: each package's steps run together, one package after another.

## Decision Outcome

Chosen option: "unpin, uninstall, install, upgrade, then pin", because it is the only option in which every valid queue runs without a step undoing or blocking another, and it keeps the package actions as one contiguous plan, so the broker still starts once per run.

- **Unpin first.** A Blocking or Gating pin refuses an upgrade. Removing it before any package action lets an upgrade queued in the same run proceed, so the queue accepts an upgrade of a Blocking- or Gating-pinned package only when an unpin of that package is also queued. A Pinning pin allows an explicit upgrade, so it needs no unpin.
- **Uninstall before install.** Replacing one package with another (removing a product and installing its successor) does not collide on files, shortcuts, or ports, and the space is freed first.
- **Install before upgrade.** New packages, which may be dependencies of the upgraded ones, exist before the upgrades run.
- **Pin last.** A pin applies to the version the run leaves installed, and a pin queued with an upgrade of the same package can never block that upgrade. A pin may follow a queued install ("Install, Pin").
- **Rules per package.** At most one package action (install, upgrade, or uninstall) and at most one pin change (pin or unpin). The newest step wins: it replaces a queued step it contradicts, including a pin with an uninstall (a removed package keeps no pin), and the note says so. A key dequeues its step only when every selected row has it, so a key pressed on a mixed selection never dequeues part of it; `x` dequeues everything. Removing or replacing an unpin also drops an upgrade that only the unpin allowed, and dequeuing an install drops a pin that follows it. The queue refuses, with a reason: an unpin of a package with no pin, an upgrade of a package that is not installed or is up to date, an install of a package that is installed, and anything but an unpin for a stale pin (a pin whose package is not installed). `QueueRules` enforces this when a key queues a step, and `QueueCheck` again when the queue becomes a plan.
- **Running it.** `PackageService.run_queue` removes pins through the `PinStore`, runs the plan exactly as before, then adds pins. The planner orders the package actions uninstall, install, upgrade (`ACTION_ORDER` is derived from `RUN_ORDER`); routing, the broker, and the executor are unchanged. When an unpin fails, that package's upgrade is skipped with the reason; when an install fails, that package's pin is skipped. A cancel skips every step that has not started.

### Consequences

- **Good**: One Review and one run for any mix of changes, with each step's route and reason, and pins and unpins listed with their results on Run and Summary.
- **Good**: The order is enforced in core, so the CLI and any future front end get it too.
- **Bad**: The CLI's plan order changes from upgrade, install, uninstall to uninstall, install, upgrade. A CLI command runs one action at a time, so only mixed retries notice.
- **Bad**: A pin that should hold the version installed before an upgrade cannot be expressed in one run; pin in a separate run first, or leave the upgrade out.
- **Neutral**: Pin changes run as the user and never prompt; Review shows their route as `User`.

### Confirmation

`tests/unit/test_queue.py` covers the run order, every replacement, revalidation after a refresh, and queued runs (order of events, a failed unpin skipping its upgrade, a failed install skipping its pin, cancel). `tests/unit/test_planner.py` checks the planner order. The UX contract tests UX-24 and UX-26 drive the queue through Pilot, and snapshots show a mixed queue on the grid and on Review.

## More Information

- Alternative 2 was rejected because a pin set before an upgrade of the same package blocks or gates that upgrade, and a pin set before an uninstall is pointless; pins before uninstalls would also force the queue to keep a pin with an uninstall, which this decision does not. The user's first suggestion put pins before uninstalls; pins go last for these reasons.
- Alternative 3 was rejected because the result would depend on key order: an upgrade queued before its unpin would fail, and Review could not show a stable order.
- Alternative 4 was rejected because it splits the package actions into one run per package, which would need a broker session (and a UAC prompt) per package, and a package that depends on another may run before it.
- **Re-evaluate when**: WinGet gains dependency-aware batch operations, or users need a pin that holds the pre-upgrade version within the same run.
