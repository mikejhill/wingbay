---
type: overview
status: active
authority: informative
criticality: low
review:
  status: unreviewed
---

# Architecture Decisions

Each file records one decision: its context, the drivers, the options considered, the choice, and its consequences. All records below are `proposed` until the maintainers accept them. Accepted records do not change; a new record supersedes them. The format is set by [ADR-0000](0000-record-architecture-decisions.md).

To add a record, copy the structure of an existing one, take the next free number, name the file `NNNN-title-with-dashes.md`, set `status: proposed`, and add it to the table below.

## Index

| ADR | Decision | Status |
| --- | --- | --- |
| [0000](0000-record-architecture-decisions.md) | Record architecture decisions in `docs/decisions` | proposed |
| [0001](0001-use-windows-powershell-5-1-for-bridge-and-broker.md) | Use Windows PowerShell 5.1 for the bridge and the broker | proposed |
| [0002](0002-read-installer-facts-through-module-com-objects.md) | Read installer facts through the module's internal COM objects | proposed |
| [0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md) | Use an optional single-UAC elevated broker over a per-run pipe | proposed |
| [0004](0004-route-items-by-installer-facts.md) | Route each item to user or admin from installer facts | proposed |
| [0005](0005-define-ports-in-core-enforced-by-import-linter.md) | Define core ports in `core/ports.py`, enforced by import-linter | proposed |
| [0006](0006-test-in-layers-with-90-percent-coverage-floor.md) | Test in layers with a 90% coverage floor | proposed |
| [0007](0007-run-mutation-testing-on-linux-with-80-percent-floor.md) | Run mutation testing on Linux with a PR diff run and an 80% floor | proposed |
| [0008](0008-define-stable-cli-exit-codes.md) | Define stable CLI exit codes | proposed |
| [0009](0009-run-user-route-items-through-module-cmdlets.md) | Run user-route items through the module cmdlets | superseded by 0012 |
| [0010](0010-draw-brand-wordmark-as-geometric-paths.md) | Draw the brand wordmark as hand-drawn geometric paths | proposed |
| [0011](0011-keep-user-files-in-xdg-folders.md) | Keep user files in XDG-style folders | proposed |
| [0012](0012-run-user-route-items-with-winget-exe.md) | Run user-route items with `winget.exe` and stream its output | proposed |
| [0013](0013-use-jq-as-the-end-to-end-test-package.md) | Use `jqlang.jq` 1.8.1 as the end-to-end test package | proposed |
| [0014](0014-read-pins-from-the-winget-pin-store.md) | Read pins from the WinGet pin store; change them with `winget pin` | proposed |
| [0015](0015-manage-every-package-in-one-grid.md) | Manage every package in one grid with a Type filter and search on the text filter | proposed |
| [0016](0016-queue-changes-and-run-them-in-a-fixed-order.md) | Queue changes across packages and run them in a fixed order: unpin, uninstall, install, upgrade, pin | proposed |
| [0017](0017-publish-releases-to-pypi-with-trusted-publishing.md) | Publish releases to PyPI with trusted publishing | proposed |
| [0018](0018-run-the-broker-with-winget-settings-that-skip-a-check.md) | Run the broker with WinGet settings that skip a check | accepted |
| [0019](0019-keep-a-history-of-changes-in-the-state-folder.md) | Keep a history of changes in the state folder | accepted |
| [0020](0020-upgrade-wingbay-from-a-helper-window.md) | Upgrade Wingbay from a helper window and check its commands | accepted; helper window superseded by 0027 |
| [0021](0021-keep-the-broker-for-the-whole-run.md) | Keep the broker for the whole run, and recover when it stops | accepted |
| [0022](0022-plan-dependencies-as-their-own-steps.md) | Plan missing dependencies as their own steps | accepted |
| [0023](0023-one-pin-key-and-a-filter-per-type.md) | One pin key and a filter per type | accepted |
| [0024](0024-a-settings-page-that-edits-the-settings-file.md) | A settings page that edits the settings file | accepted |
| [0025](0025-write-the-name-wingbay-and-say-what-a-run-accepts.md) | Write the name "Wingbay" and say what a run accepts | accepted; folder names superseded by 0026 |
| [0026](0026-spell-the-broker-folders-wingbay.md) | Spell the broker folders "Wingbay" | accepted |
| [0027](0027-upgrade-wingbay-in-the-same-terminal.md) | Upgrade Wingbay in the same terminal | accepted |
| [0028](0028-test-real-packages-on-a-pc-in-use.md) | Test real packages on a PC in use | accepted |
