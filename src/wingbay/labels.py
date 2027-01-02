"""Short labels the TUI and CLI show: headings, dialog titles, buttons, and status parts.

Labels and the status values the product defines are Title Case; full
sentences are in sentence case in :mod:`wingbay.messages` (see the Capitalization
rules in docs/design/ux-contract.md). Templates use ``str.format`` fields.
``tests/unit/test_labels.py`` checks every string here, and also scans key
bindings, column headers, tabs, table status cells, and the widgets on screen.
"""

from __future__ import annotations

from typing import Final

# Review: the broker state.
REVIEW_BROKER_READY: Final = "Broker Ready"
REVIEW_NO_BROKER: Final = "No Broker"
REVIEW_BROKER_OUTDATED: Final = "Broker Outdated"

# The bar under the package grid: the Type filter, then what is selected and queued.
SELECTED_QUEUED: Final = "{selected} Selected · {queued} Queued"
TYPE_ITEM: Final = "{key} {label}"
TYPE_COUNTED: Final = "{key} {label} ({count})"
# Review's count per step, such as ``3 Upgrade``.
SELECTION: Final = "{count} {action}"

# The details dialog.
DETAIL_ID: Final = "ID"
DETAIL_STATE: Final = "State"
DETAIL_INSTALLED: Final = "Installed"
DETAIL_AVAILABLE: Final = "Available"
DETAIL_SOURCE: Final = "Source"
DETAIL_PUBLISHER: Final = "Publisher"
DETAIL_DOWNLOAD: Final = "Download"
MICROSOFT_STORE: Final = "Microsoft Store"
DETAIL_HOMEPAGE: Final = "Homepage"
DETAIL_LICENSE: Final = "License"
RELEASE_NOTES: Final = "Release Notes"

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

# Headings on Review and Summary; the ones that are sentences are in wingbay.messages.
REVIEW_SUMMARY: Final = "{items}: {counts}   ·   UAC Prompts: {prompts} ({broker})"
REVIEW_COMMAND: Final = "WinGet Command: {command}"
SUMMARY_COUNTS: Final = "{done} Succeeded · {failed} Failed · {skipped} Skipped"
SUMMARY_STOPPED: Final = "(Stopped Early)"
RUN_LOG: Final = "Run Log"

# Dialogs.
PIN_TITLE: Final = "Pin {packages}"
CHANGE_PIN_TITLE: Final = "Unpin or Change the Pin: {packages}"
UNPIN: Final = "Unpin"
CURRENT: Final = "(Current)"
UNINSTALL_TITLE: Final = "Uninstall {packages}?"
CONFIRM_PINNED_TITLE: Final = "{action} {packages}?"
SKIP_PINNED: Final = "Skip Pinned"
INCLUDE_PINNED: Final = "{action} Pinned Too"
CANCEL: Final = "Cancel"
QUEUE_PIN: Final = "Queue Pin"
QUEUE_UNPIN: Final = "Queue Unpin"
KEEP_PACKAGES: Final = "No, Keep Them"
CONFIRM_UNINSTALL: Final = "Yes, Uninstall"
BROKER_TITLE: Final = "Broker Unavailable"
GO_BACK: Final = "Go Back"
NONE: Final = "None"
NOTICE_TITLE: Final = "Before Wingbay Runs Installers"
INSTALLER_NOTICE: Final = "Installer Notice"
I_UNDERSTAND: Final = "I Understand"
HELP_ABOUT: Final = "About Wingbay"
# Settings (UX-40).
SETTINGS: Final = "Settings"
SETTINGS_TITLE: Final = "Settings"
SETTING: Final = "Setting"
VALUE: Final = "Value"
SETTING_THEME: Final = "Theme"
SETTING_START: Final = "Start On"
SETTING_ROUTE: Final = "Unknown Elevation Runs As"
SETTING_HISTORY: Final = "History Entries Kept"
SETTING_LOGS: Final = "Run Logs Kept"
SETTING_ACCEPTED: Final = "Accepted Warnings"
SETTING_BROKER: Final = "Broker"
SETTING_SOURCES: Final = "Broker Sources"
INSTALL_BROKER: Final = "Install Broker"
UPDATE_BROKER: Final = "Update Broker"
REMOVE_BROKER: Final = "Remove Broker"
CONTINUE_WITHOUT: Final = "Continue Without It"
BROKER_LOST_TITLE: Final = "Broker Stopped"
RESTART_BROKER: Final = "Restart Broker (r)"
ONE_BY_ONE: Final = "Prompt for Each (o)"
STOP_RUN: Final = "Stop Run"
RISK_TITLE: Final = "WinGet Setting Notice"
CONTINUE: Final = "Continue"
HELP_KEYS: Final = "Keys"
HELP_COLUMNS: Final = "Columns"
HELP_TYPES: Final = "Types"
HELP_PINS: Final = "Pin Kinds"

# CLI.
CLI_PROMPTS: Final = "UAC Prompts Expected: {prompts}"
CLI_DONE: Final = "Done: {done} Succeeded, {failed} Failed, {skipped} Skipped"
CLI_MEANING: Final = "Meaning"
CLI_LOG: Final = "Log"
CLI_RUN_IT: Final = "Run It Yourself"
CLI_RUN_LOG: Final = "Run Log"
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
