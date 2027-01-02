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

# The details dialog.
DOWNLOAD_READING: Final = "Reading the download site…"
DOWNLOAD_UNKNOWN: Final = "The download site could not be read."
PUBLISHER_UNVERIFIED: Final = (
    "WinGet does not verify the publisher name. Check that the download site is theirs."
)

# Headings on Run and Summary.
RUN_HEADING: Final = "Running {items}"
RUN_PROMPTS: Final = "Expect {prompts}"
RUN_FINISHED: Final = "{done} of {total} finished"
RUN_NO_LOG: Final = "This run has no log file yet."
RUN_LOG_GONE: Final = "This run's log is no longer there."
RUN_STOPPING: Final = "Stopping after the current item…"
RUN_INTERRUPTED: Final = "Interrupted: waiting for WinGet to stop…"
SUMMARY_ALL: Final = "All {items} succeeded"

# Ctrl+C.
QUIT_AGAIN: Final = "Press Ctrl+C again to quit."
INTERRUPTED: Final = "Interrupting the run. Press Ctrl+C again to quit."
CLI_INTERRUPTED: Final = "Interrupting: waiting for WinGet to stop. Press Ctrl+C again to quit."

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

# The name, and the notice before the first run (UX-41).
NAME_ORIGIN: Final = (
    "Wingbay joins WinGet and a loading bay: the dock where packages line up and leave in "
    "one batch."
)
NOTICE_LINES: Final = (
    "Wingbay runs the installers of the packages you pick. They come from third parties, not "
    "from Wingbay, and some run as administrator, so they can change anything on this PC. "
    "Wingbay cannot see or undo what an installer does.",
    "Each install and upgrade passes --accept-package-agreements and "
    "--accept-source-agreements to WinGet, so running it accepts that package's license terms "
    "and its source's agreements for you. The details (d) show a package's license.",
    "Wingbay comes with no warranty of any kind, under the MIT license. Back up what matters, "
    "or create a restore point, before a large run.",
    "Wingbay is not affiliated with or endorsed by Microsoft.",
)
NOTICE_ONCE: Final = "This shows once; forget it on the settings page (,) to see it again."
NOTICE_CLI_YES: Final = "The --yes option accepts this notice and the agreements above."
NOTICE_NOT_SAVED: Final = "Your answer was not saved; Wingbay will show this again."

# Settings (UX-40).
BROKER_ABOUT: Final = (
    "The optional broker runs a run's administrator steps with one UAC prompt per run. "
    "It can run winget install, upgrade, and uninstall by exact ID, only for the plan you "
    "reviewed and confirmed, only from its allowed sources, and it logs each command to "
    "%ProgramData%\\Wingbay\\audit.log. It cannot take other arguments, run anything but "
    "winget.exe, accept a plan from another process, or stay running after the run. "
    "Without it, each installer that needs administrator rights asks on its own."
)
BROKER_SOURCES: Final = (
    "Sources Wingbay sends to the broker, from [broker] sources in the settings file. "
    "The broker never reads that file: it checks each source against its own list in "
    "%ProgramFiles%\\Wingbay\\allowlist.json (only winget when that file is absent), so "
    "this setting can only narrow what it runs."
)
BROKER_INSTALL_NOTE: Final = (
    "Copies the broker script into %ProgramFiles%\\Wingbay (one UAC prompt). Enter explains "
    "it first and asks."
)
BROKER_REMOVE_NOTE: Final = (
    "Deletes %ProgramFiles%\\Wingbay (one UAC prompt); the audit log is kept. Enter asks first."
)
BROKER_INSTALL_ASK: Final = (
    "Wingbay will copy its broker script into %ProgramFiles%\\Wingbay. Windows shows one UAC "
    "prompt for Windows PowerShell running Wingbay's install-broker.ps1; its details show the "
    "full command. After that, each run with administrator steps starts the broker once, for "
    "that run only.\n\n"
    "It can run winget install, upgrade, and uninstall by exact ID, for the plan you reviewed "
    "and confirmed, from allowed sources only. It cannot take other arguments, run anything but "
    "winget.exe, or stay running after the run. The installers it starts still run as "
    "administrator and can change anything on this PC.\n\n"
    "Read docs/security.md in the Wingbay repository before you install it. "
    "Settings or wingbay broker uninstall removes it."
)
# Shorter than the install text: whoever updates the broker accepted its risk at the install.
BROKER_UPDATE_ASK: Final = (
    "Wingbay will replace its broker script in %ProgramFiles%\\Wingbay with the one from this "
    "version. Windows shows one UAC prompt for Windows PowerShell running Wingbay's "
    "install-broker.ps1; its details show the full command."
)
BROKER_REMOVE_ASK: Final = (
    "Wingbay will delete %ProgramFiles%\\Wingbay. Windows shows one UAC prompt for Windows "
    "PowerShell running Wingbay's install-broker.ps1 to remove it. The audit log in "
    "%ProgramData%\\Wingbay stays. Afterwards, each installer that needs administrator rights "
    "asks on its own."
)
BROKER_ASKING: Final = "Windows is asking for administrator approval…"
BROKER_INSTALLED: Final = "The broker is installed."
BROKER_REMOVED: Final = "The broker is removed."
BROKER_SETUP_FAILED: Final = "The broker was not changed: {reason}"
ACCEPTED_RESET: Final = "Accepted warnings are forgotten; each shows again when it applies."
ACCEPTED_NOT_RESET: Final = "The accepted warnings could not be reset; see wingbay.log."
FOLDER_MISSING: Final = "The folder {folder} does not exist yet."
COPIED_PATH: Final = "Path copied."
SETTING_NOT_SAVED: Final = "This was not saved: {reason}"

# Uninstalling a package with several installed versions (ADR-0038).
CHOOSE_VERSIONS: Final = (
    "Several versions are installed. Choose the ones to remove with x; the tab key moves "
    "to the buttons."
)
NO_VERSION_CHOSEN: Final = "Choose at least one version of {name}, or keep them all."

# Risky WinGet settings (ADR-0018).
RISK_ON: Final = "{name} is on. It lets programs {allows} ({flag})."
RISK_SAFE: Final = "Wingbay never uses it, so it adds no risk here."
RISK_ONCE: Final = "You will not be asked again."
RISK_CLI_ONCE: Final = "A yes at the prompt hides this next time; --yes does not."
RISK_REVIEW: Final = "WinGet setting notice before the run: {names}."
RISK_NOT_SAVED: Final = "Your answer was not saved; Wingbay will ask again."

# CLI.
CLI_COMMANDS: Final = "WinGet commands (run them yourself in a terminal):"
