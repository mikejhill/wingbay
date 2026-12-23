"""Sentences the TUI and CLI show: placeholders, prompts, progress, and results.

Anything that reads as a sentence or a phrase with a verb is in sentence case;
short labels (headings, buttons, column headers, key descriptions, and status
values) are Title Case and live in :mod:`wingbay.labels`. Templates use
``str.format`` fields. ``tests/unit/test_labels.py`` checks every string here.
"""

from __future__ import annotations

from typing import Final

# The text filter's placeholder, per Type filter.
FILTER: Final = "Filter by name or ID (/)"
FILTER_AVAILABLE: Final = "Type to search available packages (/)"
FILTER_ALL: Final = "Type to search all packages, installed and available (/)"

# Title bar.
DEMO_SUBTITLE: Final = "Demo: synthetic packages, nothing changes"

# Headings on Run and Summary.
RUN_HEADING: Final = "Running {items}"
RUN_PROMPTS: Final = "Expect {prompts}"
RUN_FINISHED: Final = "{done} of {total} finished"
RUN_STOPPING: Final = "Stopping after the current item…"
RUN_INTERRUPTED: Final = "Interrupted: waiting for WinGet to stop…"
SUMMARY_ALL: Final = "All {items} succeeded"

# Ctrl+C.
QUIT_AGAIN: Final = "Press Ctrl+C again to quit."
INTERRUPTED: Final = "Interrupting the run. Press Ctrl+C again to quit."

# The broker cannot run the plan's admin steps.
BROKER_PROBLEM: Final = "The broker cannot run the administrator steps: {reason}."
BROKER_WITHOUT: Final = "Without it, expect {prompts}, one for each step."
BROKER_LOST: Final = (
    "The broker stopped during the run: {reason}. The next administrator step had not started."
    " Administrator steps left: {steps}."
)
BROKER_LOST_CHOICES: Final = (
    "Restart the broker with one UAC prompt, prompt for each step (an installer that cannot"
    " ask for administrator rights may fail), or stop the run here."
)

# Risky WinGet settings (ADR-0018).
RISK_ON: Final = "{name} is on. It lets programs {allows} ({flag})."
RISK_SAFE: Final = "WinGBay never uses it, so it adds no risk here."
RISK_ONCE: Final = "You will not be asked again."
RISK_CLI_ONCE: Final = "A yes at the prompt hides this next time; --yes does not."
RISK_REVIEW: Final = "WinGet setting notice before the run: {names}."
RISK_NOT_SAVED: Final = "Your answer was not saved; WinGBay will ask again."

# CLI.
CLI_COMMANDS: Final = "WinGet commands (run them yourself in a terminal):"
