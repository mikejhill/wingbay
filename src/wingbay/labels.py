"""Short labels the TUI and CLI show: headings, dialog titles, buttons, and status parts.

Labels and the status values the product defines are Title Case; full
sentences stay in sentence case where they are shown (see the Capitalization
rules in docs/design/ux-contract.md). Templates use ``str.format`` fields.
``tests/unit/test_labels.py`` checks every string here, and also scans key
bindings, column headers, tabs, table status cells, and the widgets on screen.
"""

from __future__ import annotations

from typing import Final

# Status line and Review: the broker state.
BROKER_READY: Final = "Broker Ready: One UAC Prompt per Run"
BROKER_MISSING: Final = "No Broker: Admin Items Prompt One by One"
BROKER_OUTDATED: Final = "Broker Outdated: Run 'wingbay broker install'"
BROKER_UNSUPPORTED: Final = "Broker Unsupported Here"
REVIEW_BROKER_READY: Final = "Broker Ready"
REVIEW_NO_BROKER: Final = "No Broker"

# Status line parts on the package grid, and the Type filter tabs.
NOTHING_SELECTED: Final = "Nothing Selected"
SELECTED: Final = "{count} Selected"
SELECTION: Final = "{count} {action}"
SHOWN: Final = "{count} Shown"
NOTHING_QUEUED: Final = "Nothing Queued"
QUEUED: Final = "{count} Queued"
TYPE_ITEM: Final = "{key} {label}"
TYPE_COUNTED: Final = "{key} {label} ({count})"

# The detail area under the grid.
DETAIL_PUBLISHER: Final = "Publisher"
DETAIL_HOMEPAGE: Final = "Homepage"
DETAIL_LICENSE: Final = "License"

# Status values in TUI tables. The CLI and --json keep the lowercase enum values.
ITEM_STATUS: Final = {
    "queued": "Queued",
    "running": "Running…",
    "done": "Done",
    "failed": "Failed",
    "skipped": "Skipped",
}
ROUTES: Final = {"user": "User", "admin": "Admin", "choose": "Choose"}
# The Route cell of a pin change, which WinGet makes as the user.
PIN_ROUTE: Final = "User"
NOT_RUN: Final = "Not Run"
RESTART_NEEDED: Final = "Restart Needed"

# Headings on Review, Run, and Summary.
REVIEW_SUMMARY: Final = "{items}: {counts}   ·   UAC Prompts: {prompts} ({broker})"
REVIEW_COMMAND: Final = "WinGet Command (C Copies): {command}"
RUN_HEADING: Final = "Running {items}"
RUN_PROMPTS: Final = "Expect {prompts}"
RUN_FINISHED: Final = "{done} of {total} Finished"
SUMMARY_ALL: Final = "All {items} Succeeded"
SUMMARY_COUNTS: Final = "{done} Succeeded · {failed} Failed · {skipped} Skipped"
SUMMARY_STOPPED: Final = "(Stopped Early)"
RUN_LOG: Final = "Run Log"

# Dialogs.
PIN_TITLE: Final = "Pin {packages}"
UNINSTALL_TITLE: Final = "Uninstall {packages}?"
CANCEL: Final = "Cancel"
QUEUE_PIN: Final = "Queue Pin"
KEEP_PACKAGES: Final = "No, Keep Them"
CONFIRM_UNINSTALL: Final = "Yes, Uninstall (Y)"
HELP_KEYS: Final = "Keys"
HELP_COLUMNS: Final = "Columns"
HELP_PINS: Final = "Pin Kinds"

# Title bar and filter boxes.
DEMO_SUBTITLE: Final = "Demo · Synthetic Packages, Nothing Changes"
FILTER: Final = "Filter or Search by Name or ID  (/)"

# CLI.
CLI_PROMPTS: Final = "UAC Prompts Expected: {prompts}"
CLI_COMMANDS: Final = "WinGet Commands (Run Them Yourself in a Terminal):"
CLI_DONE: Final = "Done: {done} Succeeded, {failed} Failed, {skipped} Skipped"
CLI_MEANING: Final = "Meaning"
CLI_LOG: Final = "Log"
CLI_RUN_IT: Final = "Run It Yourself"
CLI_LOGS: Final = "Logs"
CLI_BROKER: Final = "Broker"
LIST_COLUMNS: Final = ("Name", "ID", "Installed", "Available", "Source")
PLAN_COLUMNS: Final = ("#", "Action", "ID", "Version", "Route", "Why")
PATH_COLUMNS: Final = ("What", "Path", "Exists")


def counted(count: int, noun: str) -> str:
    """``count`` and ``noun``, plural unless one: ``1 Package``, ``3 Packages``."""
    return f"{count} {noun}{'' if count == 1 else 's'}"


def sentence(text: str) -> str:
    """``text`` with its first letter capitalized, as a sentence starts."""
    return text[:1].upper() + text[1:]
