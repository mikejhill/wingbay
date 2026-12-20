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

# Risky WinGet settings (ADR-0018).
RISK_ON: Final = "{name} is on: it lets WinGet {allows} ({flag})."
RISK_SAFE: Final = (
    "WinGBay and its broker never pass these flags, so WinGBay runs the same either way. "
    "Other programs running as you could still use them."
)
RISK_ONCE: Final = "Continue and WinGBay will not ask about these settings again."
RISK_CLI_ONCE: Final = "Answering yes records that you accepted them; --yes does not."
RISK_REVIEW: Final = (
    "WinGet settings that weaken its checks are on ({names}); "
    "you will be asked once before anything runs."
)
RISK_NOT_SAVED: Final = "Your answer could not be saved, so WinGBay will ask again next time."

# CLI.
CLI_COMMANDS: Final = "WinGet commands (run them yourself in a terminal):"
