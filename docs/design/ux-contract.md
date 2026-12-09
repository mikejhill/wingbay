---
type: reference
status: active
authority: normative
criticality: normal
review:
  status: unreviewed
---

# UX Contract

Each row is one promise WinGBay makes to its users, and the test that proves it. Add or change a row in the same pull request as the behavior and its test. A promise without a passing test is a bug in the contract.

Principles (P1 to P6) are defined in [philosophy.md](philosophy.md).

## Promises

Paths are relative to the repository root.

| ID | Promise | Principle | Evidence |
| --- | --- | --- | --- |
| UX-01 | First frame within 300 ms; the list loads in the background with a visible loading state. Until a list's first load finishes, it says so ("Loading updates…", "Loading installed packages…", "Loading pins…", "Searching the sources…"); the empty-state text ("Everything is up to date.") shows only after a load that returned no rows, and a failed load keeps showing its error. | P3, P4 | `tests/ux/test_ux_contract.py::test_ux_01_first_frame_and_background_load`; `tests/ux/test_ux_contract.py::test_ux_01_lists_say_loading_until_they_load`; `tests/ux/test_ux_contract.py::test_ux_01_a_failed_load_keeps_its_error`; `tests/ux/test_ux_contract.py::test_ux_01_a_failed_search_keeps_its_error`; `tests/benchmarks/test_budgets.py::test_first_frame_under_300_ms` |
| UX-02 | Nothing changes before Review: every run starts from Review, which shows every item, its route, and why. | P1 | `tests/ux/test_ux_contract.py::test_ux_02_nothing_changes_before_review` |
| UX-03 | Uninstall asks first: focus starts on No; Enter and Escape keep the packages; only Y or a click on Yes proceeds; the CLI needs `--confirm-uninstall`. | P1, P6 | `tests/ux/test_ux_contract.py::test_ux_03_uninstall_asks_first`; `tests/unit/test_cli.py::test_uninstall_needs_its_own_flag_even_with_yes` |
| UX-04 | One UAC prompt per run with the broker; Review shows the expected prompt count. | P2 | `tests/ux/test_ux_contract.py::test_ux_04_one_prompt_and_review_count`; `tests/windows/test_broker_pipe.py` (one broker per run over a real pipe) |
| UX-05 | Select-all and invert skip pinned and unknown-version packages; the Status column says which (`pinned`, `unknown ver`), the status line explains when one is highlighted, and they can still be toggled one at a time. | P1 | `tests/ux/test_ux_contract.py::test_ux_05_bulk_selection_skips_pinned_and_unknown` |
| UX-06 | Cancel stops after the current item; installers are never killed; the rest are marked skipped. | P1, P4 | `tests/ux/test_ux_contract.py::test_ux_06_cancel_stops_after_current_item` |
| UX-07 | One failure never stops the run; Summary lists failures with reasons and R retries them. | P4 | `tests/ux/test_ux_contract.py::test_ux_07_failure_continues_and_retry` |
| UX-08 | Restart-needed results show a banner on Summary and a line in CLI output. | P4 | `tests/ux/test_ux_contract.py::test_ux_08_restart_banner`; `tests/unit/test_cli.py::test_restart_needed_is_reported` |
| UX-09 | Every action has a key shown in the footer or in help (`?`). | P3 | `tests/ux/test_ux_contract.py::test_ux_09_every_action_has_a_key` |
| UX-10 | Filtering narrows the list as you type, within 50 ms per keystroke at 300 rows. | P3 | `tests/ux/test_ux_contract.py::test_ux_10_filter_as_you_type`; `tests/benchmarks/test_budgets.py::test_filter_keystroke_under_50_ms_at_300_rows` |
| UX-11 | Text from catalogs and installers is stripped of control characters before display. | P1, P4 | `tests/ux/test_ux_contract.py::test_ux_11_control_characters_stripped` |
| UX-12 | Scripted use is safe: non-interactive runs need `--yes`; exit codes are stable and documented. | P6 | `tests/ux/test_ux_contract.py::test_ux_12_scripted_use_is_safe`; `tests/unit/test_cli.py` (one test per exit code) |
| UX-13 | The dark, light, and black themes are all legible, `T` cycles through them, and the black theme keeps the screen and table rows pure black while its chrome stays separated: lifted near-black surfaces, visible borders, and a visible cursor and focus (snapshot-tested at 100x24 and 160x48). | P3 | `tests/ux/test_ux_contract.py::test_ux_13_every_theme_legible`; `tests/ux/test_ux_contract.py::test_ux_13_black_theme_keeps_black_and_separates_its_parts`; `tests/snapshots/` |
| UX-14 | When the broker is unavailable or fails, the run continues with per-item prompts and says so. | P2, P4 | `tests/ux/test_ux_contract.py::test_ux_14_broker_fallback_is_announced` |
| UX-15 | `--demo` shows the full flow with synthetic packages and changes nothing on the PC. | P1, P5 | `tests/ux/test_ux_contract.py::test_ux_15_demo_changes_nothing` |
| UX-16 | Every run keeps logs: the Run screen shows a live, timestamped log with WinGet's own output, phase timings, and a heartbeat while an installer is silent; Summary keeps the whole run log on screen; Enter opens an item's full log (output, exit code and meaning, WinGet's log) and O opens the run's log folder; the CLI prints each failure's reason, meaning, and log path. | P4 | `tests/ux/test_ux_contract.py::test_ux_16_run_logs_are_visible_during_and_after`; `tests/unit/test_cli.py::test_failures_show_reason_meaning_and_command`; `tests/unit/test_journal.py` |
| UX-17 | The plain `winget` command for any item can be seen and copied (C) on the lists, Review, and Summary; the CLI prints it with `--print-winget-commands`. | P1, P6 | `tests/ux/test_ux_contract.py::test_ux_17_winget_command_can_be_copied_everywhere`; `tests/unit/test_cli.py::test_print_winget_commands_with_dry_run`; `tests/unit/test_commands.py` |
| UX-18 | The Updates, Installed, and Search lists show whether each action needs administrator rights (`Admin`, `User`, `May prompt`, `Unknown`); the column loads in the background with a `…` placeholder and never delays the list. | P2, P3 | `tests/ux/test_ux_contract.py::test_ux_18_admin_column_loads_in_the_background`; `tests/unit/test_service.py` |
| UX-19 | On the lists, Tab and Shift+Tab switch to the next and previous view (Updates, Installed, Search, Pins, wrapping) and focus its table, from the table or the filter box. | P3 | `tests/ux/test_ux_contract.py::test_ux_19_tab_and_shift_tab_switch_views` |
| UX-20 | `p` pins the selected packages, or the highlighted one, as Pinning, Blocking, or Gating with a validated range; `P` unpins after a confirmation; the Pins tab lists every pin with its kind and range; Escape changes nothing, and each failure is reported by package. | P2 | `tests/ux/test_ux_contract.py::test_ux_20_pin_with_a_range_then_unpin`; `tests/ux/test_ux_contract.py::test_ux_20_bulk_pin_reports_each_failure`; `tests/ux/test_ux_contract.py::test_ux_20_escape_pins_nothing`; `tests/unit/test_pins.py` |
| UX-21 | Tables size their columns from their content and fill the width: short columns such as Status, Route, and Admin are never cut from 100 columns up, Name, Package, Id, Why, Detail, and Result take the rest, and the columns refit when the terminal resizes or a value changes (such as `queued` to `running…`). | P3 | `tests/ux/test_ux_contract.py::test_ux_21_run_columns_fit_status_and_detail`; `tests/ux/test_ux_contract.py::test_ux_21_list_columns_fit_and_refit_on_resize` |
| UX-22 | Labels are Title Case: tabs, column headers, buttons, dialog titles, headings, border titles, key descriptions in the footer and bindings, status-line labels, and CLI labels. Full sentences stay in sentence case. | P3 | `tests/unit/test_labels.py`; `tests/ux/test_ux_contract.py::test_ux_22_labels_are_title_case_on_every_screen` |

## Visual Design

- **Themes:** three themes, `wingbay-dark` (default), `wingbay-light`, and `wingbay-black`, defined in `src/wingbay/tui/themes.py`. `wingbay-black` is for OLED screens: the screen, table rows, and scrollbar tracks are pure `#000000`, and `app.tcss` drops Textual's grey focus tint under it. The chrome is lifted just enough to separate: inputs, tabs, and dialogs on a `#0D0D0D` surface; the title bar, table header row, status lines, and footer on a `#161616` panel; each table has a border that turns primary blue when it has focus; and the cursor of an unfocused table stays visible. Text is white and the accents match the dark theme. Choose one with `ui.theme` (`dark`, `light`, or `black`) in the settings file; `T` cycles dark, light, black at run time. All three are snapshot-tested (UX-13).
- **Color:** one primary blue plus neutrals; amber is the accent and the warning color, red is errors, and green is success. Body text meets WCAG AA contrast in every theme. Never carry meaning by color alone: every state also has a word or a mark.
- **Marks:** `■` selected. Words, not symbols, carry every other state: the Status column (`pinned`, `unknown ver`), the Admin column (`Admin`, `User`, `May prompt`, `Unknown`, `…` while loading), and run status words (`queued`, `running`, `done`, `failed`, `skipped`) that match the CLI output. Help (`?`) lists them under Columns.
- **Layout:** a one-line title bar (title and sub-title; no icon, not clickable), one content area, a status line, and the footer with key hints. Modal dialogs are used only for uninstall confirmation and help.
- **Text:** plain, short, and specific. Name the package and the reason; say what the user can do next. Catalog and installer text is sanitized and truncated before display (UX-11).
- **Capitalization:** labels are Title Case (UX-22): tab names, column headers, buttons, dialog titles, headings, border titles, key descriptions, status-line labels such as `Broker Ready: One UAC Prompt per Run`, and CLI labels such as `UAC Prompts Expected` and `Meaning:`. Every word is capitalized except articles, conjunctions, and short prepositions (`a`, `and`, `by`, `of`, `per`, `to`, and similar) that are not first or last; a colon splits a label in two. Full sentences (notes, hints, errors, and progress such as `Loading updates…`) keep sentence case. Three kinds of text keep their own spelling: status words in table cells (`queued`, `running…`, `done`, `failed`, `skipped`, `pinned`, `unknown ver`) stay lowercase so they match the CLI output and read as values, not labels; key names stay as typed (`p`, `space`, `f5`); and quoted commands and catalog text are shown as they are. Short labels live in `src/wingbay/labels.py`; `tests/unit/test_labels.py` checks them, every binding description, and every column header, and the UX-22 Pilot test walks each screen's widgets.
- **Columns:** tables fit their columns to their content and fill the width (UX-21). Short columns get their widest value; the name and explanation columns share the rest and are the only ones cut when the terminal is narrow.
- **Sizes:** layouts must work from 100x24 up; snapshots cover 100x24 and 160x48.
