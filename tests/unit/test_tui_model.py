"""Package grid state without Textual."""

from __future__ import annotations

import pytest

from tests.support.builders import package
from wingbay.core.pins import Pin, PinKind
from wingbay.models import Action, Package, Privilege
from wingbay.tui.model import (
    MARK_NONE,
    MARK_SELECTED,
    PRIVILEGE_PENDING,
    GridState,
    Hints,
    Load,
    RowState,
    Rules,
    TypeFilter,
)

WIDGET = package("Contoso.Widget", name="Widget")
GADGET = package("Fabrikam.Gadget", name="Gadget", available=None)
PINNED = package("Contoso.Pinned", name="Pinned", pinned=True)
OLD = package("Contoso.Old", name="Old", installed="Unknown")
FOUND = package("Northwind.Tool", name="Tool", installed=None, available="3.0")


def grid(*installed: Package) -> GridState:
    state = GridState()
    state.replace_installed(list(installed))
    return state


def test_row_state_lets_a_pin_and_an_unknown_version_win_over_an_update() -> None:
    assert [RowState.of(p) for p in (WIDGET, GADGET, PINNED, OLD, FOUND)] == [
        RowState.UPGRADE,
        RowState.INSTALLED,
        RowState.PINNED,
        RowState.UNKNOWN_VERSION,
        RowState.NOT_INSTALLED,
    ]


def test_type_filters_come_in_order_and_pick_their_rows() -> None:
    rows = [WIDGET, GADGET, PINNED, FOUND]
    picked = {kind.label: [p.name for p in rows if kind.includes(p)] for kind in TypeFilter}

    assert picked == {
        "All": ["Widget", "Gadget", "Pinned", "Tool"],
        "Upgrades": ["Widget", "Pinned"],
        "Installed": ["Widget", "Gadget", "Pinned"],
        "Pinned": ["Pinned"],
        "Not Installed": ["Tool"],
    }


def test_text_filter_matches_name_or_id_ignoring_case() -> None:
    state = grid(WIDGET, GADGET)

    state.query = "fabrikam"
    assert state.visible() == [GADGET]
    state.query = "WIDG"
    assert state.visible() == [WIDGET]
    state.query = "  "
    assert state.visible() == [WIDGET, GADGET]


def test_search_results_join_after_installed_rows_without_duplicates() -> None:
    state = grid(WIDGET)
    state.query = "o"
    state.start_search("o")
    assert state.search is Load.LOADING

    assert state.replace_found("o", [package("Contoso.Widget", installed=None), FOUND])

    assert [p.id for p in state.rows()] == [WIDGET.id, FOUND.id]
    assert state.counts()[TypeFilter.NOT_INSTALLED] == 1


def test_results_of_the_current_search_match_even_without_the_text() -> None:
    state = grid()
    state.query = "tool-moniker"

    state.replace_found("tool-moniker", [FOUND])

    assert state.visible() == [FOUND], "WinGet matched a moniker the grid cannot see"


def test_stale_search_results_are_dropped() -> None:
    state = grid()
    state.query = "newer"

    assert not state.replace_found("older", [FOUND])
    assert not state.search_failed("older", "boom")
    assert state.rows() == []
    assert state.search_failed("newer", "boom")
    assert (state.search, state.search_error) == (Load.FAILED, "boom")


def test_a_new_search_keeps_selected_results() -> None:
    state = grid()
    state.query = "tool"
    state.replace_found("tool", [FOUND])
    state.selection.toggle(FOUND.id)

    state.query = "other"
    state.replace_found("other", [])
    assert FOUND in state.rows()
    assert state.visible() == []

    state.query = ""
    state.clear_search()
    assert state.search is Load.IDLE
    assert state.selected() == [FOUND]


def test_pins_without_an_installed_package_get_a_row() -> None:
    state = grid(WIDGET)

    state.replace_pins([Pin("Contoso.Gone", PinKind.BLOCKING, "winget")], None)

    gone = state.rows()[-1]
    assert (gone.id, gone.pinned, gone.is_installed) == ("Contoso.Gone", True, False)
    state.type = TypeFilter.PINNED
    assert state.visible() == [gone]


def test_marks_show_only_the_selection() -> None:
    state = grid(WIDGET, PINNED)
    state.selection.toggle(WIDGET.id)

    assert [state.mark(p) for p in (WIDGET, PINNED)] == [MARK_SELECTED, MARK_NONE]


def test_privilege_follows_the_rows_main_action() -> None:
    state = grid(WIDGET, GADGET)

    assert state.privilege(WIDGET) == PRIVILEGE_PENDING
    state.privileges[(Action.UPGRADE, WIDGET.id)] = Privilege.ADMIN
    state.privileges[(Action.UNINSTALL, WIDGET.id)] = Privilege.USER

    assert state.privilege(WIDGET) == "Admin", "an update makes upgrade the main action"
    assert state.missing_privileges([WIDGET, GADGET, FOUND]) == [
        (Action.UNINSTALL, [GADGET]),
        (Action.INSTALL, [FOUND]),
    ]
    assert state.privilege(Package("Contoso.Gone", "Gone", pinned=True)) == "Unknown"


def test_refresh_drops_vanished_selections() -> None:
    state = grid(WIDGET, GADGET)
    state.selection.toggle(GADGET.id)

    state.replace_installed([WIDGET])

    assert state.summary() == "Nothing Selected"


@pytest.mark.parametrize(
    ("action", "chosen", "reasons"),
    [
        (Action.UPGRADE, ["Widget"], ["up to date", "not installed"]),
        (Action.INSTALL, ["Tool"], ["already installed", "already installed"]),
        (Action.UNINSTALL, ["Widget", "Gadget"], ["not installed"]),
    ],
)
def test_split_keeps_rows_the_action_fits(
    action: Action, chosen: list[str], reasons: list[str]
) -> None:
    state = grid(WIDGET, GADGET)

    split = state.split(action, [WIDGET, GADGET, FOUND])

    assert [p.name for p in split.chosen] == chosen
    assert [s.reason for s in split.skipped] == reasons


def test_install_needs_a_source_and_skips_orphan_pins() -> None:
    local = package("Contoso.Local", installed=None, source=None)
    orphan = Package("Contoso.Gone", "Gone", source="winget", pinned=True)

    assert Rules.reason(Action.INSTALL, local, None) == "no source to install from"
    assert Rules.reason(Action.INSTALL, orphan, None) == "not installed"
    assert Rules.primary(local) is None


@pytest.mark.parametrize(
    ("kind", "refused"),
    [(PinKind.PINNING, False), (PinKind.BLOCKING, True), (PinKind.GATING, True)],
)
def test_only_a_pinning_pin_allows_an_explicit_upgrade(kind: PinKind, refused: bool) -> None:
    reason = Rules.reason(Action.UPGRADE, PINNED, Pin(PINNED.id, kind))

    assert (reason is not None) is refused
    if refused:
        assert reason == f"{kind.label} pin; press P to unpin it first"


def test_enter_upgrades_or_installs_and_never_uninstalls() -> None:
    state = grid(WIDGET, GADGET)

    requests, split = state.natural([WIDGET, GADGET, FOUND])

    assert [(r.package.name, r.action) for r in requests] == [
        ("Widget", Action.UPGRADE),
        ("Tool", Action.INSTALL),
    ]
    assert split.note("upgrade or install") == "Skips 1 of 3 selected: Gadget (up to date)."


def test_note_groups_reasons_and_counts_the_rest() -> None:
    many = [package(f"Contoso.App{i}", name=f"App {i}", available=None) for i in range(5)]
    split = grid(*many).split(Action.UPGRADE, many)

    assert split.note("upgrade") == (
        "Nothing to upgrade: App 0, App 1, App 2 and 2 more (up to date)."
    )
    assert grid().split(Action.UPGRADE, []).note("upgrade") == ""


def test_pin_and_unpin_targets() -> None:
    state = grid(WIDGET, PINNED)
    state.replace_pins([Pin(PINNED.id, PinKind.GATING, "winget", "1.*")], None)

    assert [p.name for p in state.pinnable([WIDGET, FOUND]).chosen] == ["Widget"]
    pins, split = state.unpinnable([WIDGET, PINNED, package("Contoso.Flag", pinned=True)])
    assert [(p.package_id, p.kind) for p in pins] == [
        (PINNED.id, PinKind.GATING),
        ("Contoso.Flag", PinKind.PINNING),
    ]
    assert [s.reason for s in split.skipped] == ["not pinned"]


def test_targets_fall_back_to_the_highlighted_row() -> None:
    state = grid(WIDGET, GADGET)

    assert state.targets(GADGET) == [GADGET]
    assert state.targets(None) == []
    state.selection.toggle(WIDGET.id)
    assert state.targets(GADGET) == [WIDGET]
    assert state.summary() == "1 Selected"


def test_hints_name_the_pin_kind_and_range() -> None:
    gating = Hints.of(PINNED, Pin(PINNED.id, PinKind.GATING, version="1.*"))

    assert gating is not None
    assert "Gating 1.*" in gating
    assert "Pinning" in (Hints.of(PINNED, None) or "")
    assert "Unknown installed version" in (Hints.of(OLD, None) or "")
    assert Hints.of(WIDGET, None) is None


def test_failed_load_keeps_its_message() -> None:
    state = GridState()
    state.start_loading()
    state.failed("boom")

    assert (state.load, state.error) == (Load.FAILED, "boom")
