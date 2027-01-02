---
type: overview
status: active
authority: informative
criticality: low
review:
  status: unreviewed
---

# Architecture Decisions

Each file records one decision: its context, the drivers, the options considered, the choice, and its consequences. A record is `proposed` until the maintainer accepts it. Accepted records do not change; a new record supersedes them. Records up to 0028 may name modules by the paths they had before [ADR-0029](0029-divide-code-by-feature.md), which maps old paths to new ones. The format is set by [ADR-0000](0000-record-architecture-decisions.md).

To add a record, copy the structure of an existing one, take the next free number, name the file `NNNN-title-with-dashes.md`, set `status: proposed`, and add it to the table below.

## Index

| ADR | Decision | Status |
| --- | --- | --- |
| [0000](0000-record-architecture-decisions.md) | Record architecture decisions in `docs/decisions` | accepted |
| [0001](0001-use-windows-powershell-5-1-for-bridge-and-broker.md) | Use Windows PowerShell 5.1 for the bridge and the broker | accepted |
| [0002](0002-read-installer-facts-through-module-com-objects.md) | Read installer facts through the module's internal COM objects | accepted |
| [0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md) | Use an optional single-UAC elevated broker over a per-run pipe | accepted |
| [0004](0004-route-items-by-installer-facts.md) | Route each item to user or admin from installer facts | accepted |
| [0005](0005-define-ports-in-core-enforced-by-import-linter.md) | Define core ports in `core/ports.py`, enforced by import-linter | superseded by 0029 |
| [0006](0006-test-in-layers-with-90-percent-coverage-floor.md) | Test in layers with a 90% coverage floor | accepted |
| [0007](0007-run-mutation-testing-on-linux-with-80-percent-floor.md) | Run mutation testing on Linux with a PR diff run and an 80% floor | accepted |
| [0008](0008-define-stable-cli-exit-codes.md) | Define stable CLI exit codes | accepted |
| [0009](0009-run-user-route-items-through-module-cmdlets.md) | Run user-route items through the module cmdlets | superseded by 0012 |
| [0010](0010-draw-brand-wordmark-as-geometric-paths.md) | Draw the brand wordmark as hand-drawn geometric paths | accepted |
| [0011](0011-keep-user-files-in-xdg-folders.md) | Keep user files in XDG-style folders | accepted |
| [0012](0012-run-user-route-items-with-winget-exe.md) | Run user-route items with `winget.exe` and stream its output | accepted |
| [0013](0013-use-jq-as-the-end-to-end-test-package.md) | Use `jqlang.jq` 1.8.1 as the end-to-end test package | accepted |
| [0014](0014-read-pins-from-the-winget-pin-store.md) | Read pins from the WinGet pin store; change them with `winget pin` | accepted |
| [0015](0015-manage-every-package-in-one-grid.md) | Manage every package in one grid with a Type filter and search on the text filter | accepted |
| [0016](0016-queue-changes-and-run-them-in-a-fixed-order.md) | Queue changes across packages and run them in a fixed order: unpin, uninstall, install, upgrade, pin | accepted |
| [0017](0017-publish-releases-to-pypi-with-trusted-publishing.md) | Publish releases to PyPI with trusted publishing | accepted |
| [0018](0018-run-the-broker-with-winget-settings-that-skip-a-check.md) | Run the broker with WinGet settings that skip a check | accepted |
| [0019](0019-keep-a-history-of-changes-in-the-state-folder.md) | Keep a history of changes in the state folder | accepted |
| [0020](0020-upgrade-wingbay-from-a-helper-window.md) | Upgrade Wingbay from a helper window and check its commands | accepted; helper window superseded by 0027 |
| [0021](0021-keep-the-broker-for-the-whole-run.md) | Keep the broker for the whole run, and recover when it stops | accepted |
| [0022](0022-plan-dependencies-as-their-own-steps.md) | Plan missing dependencies as their own steps | accepted |
| [0023](0023-one-pin-key-and-a-filter-per-type.md) | One pin key and a filter per type | accepted; pin key superseded by 0033 |
| [0024](0024-a-settings-page-that-edits-the-settings-file.md) | A settings page that edits the settings file | accepted |
| [0025](0025-write-the-name-wingbay-and-say-what-a-run-accepts.md) | Write the name "Wingbay" and say what a run accepts | accepted; folder names superseded by 0026 |
| [0026](0026-spell-the-broker-folders-wingbay.md) | Spell the broker folders "Wingbay" | accepted |
| [0027](0027-upgrade-wingbay-in-the-same-terminal.md) | Upgrade Wingbay in the same terminal | accepted |
| [0028](0028-test-real-packages-on-a-pc-in-use.md) | Test real packages on a PC in use | accepted |
| [0029](0029-divide-code-by-feature.md) | Divide code by feature | accepted |
| [0030](0030-skip-an-upgrade-the-publisher-denied-before.md) | Skip an upgrade the publisher denied before | accepted |
| [0031](0031-clear-an-exact-version-pin-on-self-upgrade.md) | Clear an exact version pin on self-upgrade | accepted |
| [0032](0032-let-every-dialog-button-take-focus.md) | Let every dialog button take focus | accepted; `y` superseded by 0034 |
| [0033](0033-pin-at-once-and-pick-the-kind-with-shift-p.md) | Pin at once, and pick the kind with Shift+P | accepted |
| [0034](0034-take-no-letter-for-yes-in-a-dialog.md) | Take no letter for yes in a dialog | accepted |
| [0035](0035-quit-only-with-ctrl-c-twice.md) | Quit only with Ctrl+C twice | accepted; `q` in Help superseded by 0039 |
| [0036](0036-end-the-brokers-winget-when-the-pipe-closes.md) | End the broker's WinGet when the pipe closes | accepted |
| [0037](0037-keep-one-log-per-run.md) | Keep one log per run | accepted; `[seq]` mark superseded by 0045 |
| [0038](0038-choose-among-installed-versions-to-uninstall.md) | Choose among installed versions to uninstall | accepted |
| [0039](0039-select-with-x-and-leave-pages-with-q.md) | Select with x, dequeue with z, and leave pages with q | accepted |
| [0040](0040-confirm-actions-on-pinned-packages-when-queued.md) | Confirm actions on pinned packages when queued | accepted |
| [0041](0041-keep-run-logs-in-one-folder.md) | Keep run logs in one folder | accepted |
| [0045](0045-mark-run-log-lines-with-the-package-name.md) | Mark run log lines with the package name | accepted |
| [0042](0042-show-the-download-site-beside-the-publisher.md) | Show the download site beside the publisher | accepted |
| [0043](0043-read-release-notes-from-winget-manifests.md) | Read release notes from WinGet manifests | accepted |
| [0044](0044-read-ahead-for-review.md) | Read ahead for Review | accepted |
