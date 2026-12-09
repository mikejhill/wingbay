"""Main screen state without Textual."""

from __future__ import annotations

from tests.support.builders import package
from wingbay.models import Action, Privilege
from wingbay.tui.model import (
    MARK_NONE,
    MARK_SELECTED,
    PRIVILEGE_PENDING,
    STATUS_PINNED,
    STATUS_UNKNOWN_VERSION,
    MainState,
    Tab,
    TabState,
)

WIDGET = package("Contoso.Widget", name="Widget")
GADGET = package("Fabrikam.Gadget", name="Gadget", available=None)
PINNED = package("Contoso.Pinned", name="Pinned", pinned=True)


def test_tabs_map_to_actions_and_labels() -> None:
    assert [(t.action, t.label) for t in Tab] == [
        (Action.UPGRADE, "Updates"),
        (Action.UNINSTALL, "Installed"),
        (Action.INSTALL, "Search"),
    ]


def test_filter_matches_name_or_id_ignoring_case() -> None:
    state = TabState(Tab.INSTALLED, [WIDGET, GADGET])

    state.query = "fabrikam"
    assert state.visible() == [GADGET]
    state.query = "WIDG"
    assert state.visible() == [WIDGET]
    state.query = "  "
    assert state.visible() == [WIDGET, GADGET]


def test_marks_show_only_the_selection() -> None:
    state = TabState(Tab.UPDATES, [WIDGET, PINNED])
    state.selection.toggle(WIDGET.id)

    assert [state.mark(p) for p in (WIDGET, PINNED, GADGET)] == [
        MARK_SELECTED,
        MARK_NONE,
        MARK_NONE,
    ]


def test_status_says_why_bulk_selection_skips_a_row() -> None:
    unknown = package("Contoso.Old", installed="Unknown")

    assert TabState.status(PINNED) == STATUS_PINNED
    assert TabState.status(unknown) == STATUS_UNKNOWN_VERSION
    assert TabState.status(WIDGET) == ""


def test_privileges_show_a_placeholder_until_loaded() -> None:
    state = MainState()
    state.load_installed([WIDGET, GADGET])

    assert state.privilege(Tab.UPDATES, WIDGET) == PRIVILEGE_PENDING
    state.privileges[(Action.UPGRADE, WIDGET.id)] = Privilege.ADMIN

    assert state.privilege(Tab.UPDATES, WIDGET) == "Admin"
    assert state.privilege(Tab.INSTALLED, WIDGET) == PRIVILEGE_PENDING, "per action"
    assert state.missing_privileges(Tab.UPDATES) == []
    assert state.missing_privileges(Tab.INSTALLED) == [WIDGET, GADGET]


def test_load_installed_fills_updates_with_upgradable_only() -> None:
    state = MainState()

    state.load_installed([WIDGET, GADGET])

    assert state[Tab.UPDATES].packages == [WIDGET]
    assert state[Tab.INSTALLED].packages == [WIDGET, GADGET]


def test_refresh_drops_vanished_selections() -> None:
    state = MainState()
    state.load_installed([WIDGET, GADGET])
    state[Tab.INSTALLED].selection.toggle(GADGET.id)

    state.load_installed([WIDGET])

    assert state.selected_count == 0


def test_requests_and_summary_across_tabs() -> None:
    state = MainState()
    state.load_installed([WIDGET, GADGET])
    state[Tab.UPDATES].selection.toggle(WIDGET.id)
    state[Tab.INSTALLED].selection.toggle(GADGET.id)

    assert [(r.package.id, r.action) for r in state.requests()] == [
        (WIDGET.id, Action.UPGRADE),
        (GADGET.id, Action.UNINSTALL),
    ]
    assert state.summary() == "1 Upgrade · 1 Uninstall"
    state.clear_selections()
    assert state.summary() == "Nothing Selected"
