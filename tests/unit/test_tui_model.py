"""Package grid state without Textual."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.support.builders import package
from wingbay.packages import Action, Package
from wingbay.pins import Pin, PinKind
from wingbay.planning import PinRequest, Privilege, Step
from wingbay.tui.model import (
    MARK_NONE,
    MARK_SELECTED,
    PRIVILEGE_PENDING,
    READ_AHEAD,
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
# WinGet keeps a pin for a package that is not installed.
STALE = Package("Contoso.Gone", "Contoso.Gone", source="winget", pinned=True)


def grid(*installed: Package) -> GridState:
    state = GridState()
    state.replace_installed(list(installed))
    return state


def test_row_state_lets_a_pin_and_an_unknown_version_win_over_an_update() -> None:
    assert [RowState.of(p) for p in (WIDGET, GADGET, PINNED, OLD, FOUND, STALE)] == [
        RowState.UPGRADE,
        RowState.INSTALLED,
        RowState.PINNED,
        RowState.UNKNOWN_VERSION,
        RowState.AVAILABLE,
        RowState.STALE_PIN,
    ]


def test_type_filters_come_in_order_and_pick_their_rows() -> None:
    rows = [WIDGET, GADGET, PINNED, FOUND, STALE]
    picked = {kind.label: [p.name for p in rows if kind.includes(p)] for kind in TypeFilter}

    assert picked == {
        "Installed": ["Widget", "Gadget", "Pinned"],
        "Upgrades": ["Widget", "Pinned"],
        "Pinned": ["Pinned", "Contoso.Gone"],
        "Available": ["Tool"],
        "All": ["Widget", "Gadget", "Pinned", "Tool", "Contoso.Gone"],
    }
    assert list(picked) == ["Installed", "Upgrades", "Pinned", "Available", "All"]
    assert [kind.key for kind in TypeFilter] == ["1", "2", "3", "4", "5"]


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
    state.type = TypeFilter.ALL
    state.query = "o"
    state.start_search("o")
    assert state.search is Load.LOADING

    assert state.replace_found("o", [package("Contoso.Widget", installed=None), FOUND])

    assert [p.id for p in state.rows()] == [WIDGET.id, FOUND.id]
    assert state.counts()[TypeFilter.ALL] == 2, "All is installed plus new"
    assert state.counts()[TypeFilter.AVAILABLE] == 0, "Available keeps its own text and search"


def test_available_and_all_need_filter_text_but_always_show_the_queue() -> None:
    state = grid(WIDGET, GADGET)
    state.type = TypeFilter.ALL
    state.query = "tool"
    state.replace_found("tool", [FOUND])
    state.queue_step(Step.INSTALL, [FOUND])
    state.queue_step(Step.UPGRADE, [WIDGET])

    assert state.visible() == [WIDGET, FOUND], "a queued row shows though it does not match"
    state.query = ""
    state.clear_search()
    assert state.needs_text
    assert state.visible() == [WIDGET, FOUND], "without text, only the queue"
    state.type = TypeFilter.AVAILABLE
    assert state.visible() == [FOUND]

    state.dequeue([FOUND])
    assert state.visible() == [FOUND], "a dequeued row stays, so it can be queued again"
    state.forget_dequeued()
    assert state.visible() == [], "and leaves once the user moves on"
    state.type = TypeFilter.INSTALLED
    assert not state.needs_text
    assert state.visible() == [WIDGET, GADGET]


def test_results_of_the_current_search_match_even_without_the_text() -> None:
    state = grid()
    state.type = TypeFilter.AVAILABLE
    state.query = "tool-moniker"

    state.replace_found("tool-moniker", [FOUND])

    assert state.visible() == [FOUND], "WinGet matched a moniker the grid cannot see"


def test_stale_search_results_are_dropped() -> None:
    state = grid()
    state.type = TypeFilter.ALL
    state.query = "newer"

    assert not state.replace_found("older", [FOUND])
    assert not state.search_failed("older", "boom")
    assert state.rows() == []
    assert state.search_failed("newer", "boom")
    assert (state.search, state.search_error) == (Load.FAILED, "boom")


def test_a_new_search_keeps_selected_results() -> None:
    state = grid()
    state.type = TypeFilter.ALL
    state.query = "tool"
    state.replace_found("tool", [FOUND])
    state.selection.toggle(FOUND.id)

    state.query = "other"
    state.replace_found("other", [])
    assert FOUND in state.rows()
    assert state.visible() == []

    state.type = TypeFilter.ALL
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
    assert state.privilege(STALE) == "", "a stale pin has no action, so no Admin cell"


def test_refresh_drops_vanished_selections() -> None:
    state = grid(WIDGET, GADGET)
    state.selection.toggle(GADGET.id)

    state.replace_installed([WIDGET])

    assert state.summary() == "0 Selected · 0 Queued"


@pytest.mark.parametrize(
    ("step", "chosen", "reasons"),
    [
        (Step.UPGRADE, ["Widget"], ["up to date", "not installed"]),
        (Step.INSTALL, ["Tool"], ["already installed", "already installed"]),
        (Step.UNINSTALL, ["Widget", "Gadget"], ["not installed"]),
    ],
)
def test_queueing_keeps_rows_the_step_fits(
    step: Step, chosen: list[str], reasons: list[str]
) -> None:
    state = grid(WIDGET, GADGET)

    queued = state.queue_step(step, [WIDGET, GADGET, FOUND])

    assert [p.name for p in queued.added] == chosen
    assert [s.reason for s in queued.split.skipped] == reasons
    assert all(state.queue.steps(p.id) == (step,) for p in queued.added)


def test_a_step_some_rows_have_is_queued_on_all() -> None:
    state = grid(WIDGET, PINNED)
    state.queue_step(Step.UPGRADE, [WIDGET])

    queued = state.queue_step(Step.UPGRADE, [WIDGET, PINNED])

    assert queued.added == [WIDGET, PINNED]
    assert queued.replaced == []
    assert len(state.queue) == 2
    assert queued.message() == "Queued Upgrade for 2 packages."


def test_a_step_every_row_has_is_dequeued() -> None:
    state = grid(WIDGET, PINNED)
    state.replace_pins([Pin(PINNED.id, PinKind.BLOCKING, "winget")], None)
    state.queue_step(Step.UPGRADE, [WIDGET])

    queued = state.queue_step(Step.UPGRADE, [WIDGET])
    assert (queued.removed, len(state.queue)) == ([WIDGET], 0)
    assert queued.message() == "Dequeued Upgrade for 1 package."

    state.queue_step(Step.UNPIN, [PINNED])
    state.queue_step(Step.UPGRADE, [PINNED])
    assert state.queue_step(Step.UNPIN, [PINNED]).message() == (
        "Dequeued Unpin for 1 package. This also dequeued a step that needed it for 1 package."
    )
    assert len(state.queue) == 0


def test_a_new_action_replaces_the_queued_one_and_says_so() -> None:
    state = grid(WIDGET, GADGET)
    state.queue_step(Step.UPGRADE, [WIDGET])

    queued = state.queue_step(Step.UNINSTALL, [WIDGET, GADGET])

    assert state.queued(WIDGET) == "Uninstall"
    assert queued.message() == (
        "Queued Uninstall for 2 packages. This replaced an earlier step for 1 package."
    )


def test_a_stale_pin_only_takes_an_unpin() -> None:
    state = grid()
    state.replace_pins([Pin(STALE.id, PinKind.BLOCKING, "winget")], None)
    gone = state.rows()[0]

    for step in (Step.UPGRADE, Step.INSTALL, Step.UNINSTALL, Step.PIN):
        assert state.queue_step(step, [gone]).added == [], step
    assert state.queue_step(Step.UNPIN, [gone]).added == [gone]
    assert state.queue.unpins()[0].kind is PinKind.BLOCKING
    assert "only an unpin (p) applies" in (Hints.of(gone, state.pin_of(gone)) or "")


def test_install_needs_a_source() -> None:
    local = package("Contoso.Local", installed=None, source=None)

    assert grid().queue_step(Step.INSTALL, [local]).split.skipped[0].reason == (
        "no source to install from"
    )
    assert Rules.primary(local) is None


@pytest.mark.parametrize(
    ("kind", "refused"),
    [(PinKind.PINNING, False), (PinKind.BLOCKING, True), (PinKind.GATING, True)],
)
def test_only_a_pinning_pin_allows_an_upgrade_without_an_unpin(
    kind: PinKind, refused: bool
) -> None:
    state = grid(PINNED)
    state.replace_pins([Pin(PINNED.id, kind)], None)

    queued = state.queue_step(Step.UPGRADE, [PINNED])

    assert (queued.added == []) is refused
    if refused:
        assert queued.split.skipped[0].reason == f"{kind.label} pin; queue an unpin (p) first"
        state.queue_step(Step.UNPIN, [PINNED])
        assert state.queue_step(Step.UPGRADE, [PINNED]).added == [PINNED], "unpin runs first"


def test_note_groups_reasons_and_counts_the_rest() -> None:
    many = [package(f"Contoso.App{i}", name=f"App {i}", available=None) for i in range(5)]
    queued = grid(*many).queue_step(Step.UPGRADE, many)

    assert queued.message() == ("Nothing to upgrade: App 0, App 1, App 2 and 2 more (up to date).")
    assert grid().queue_step(Step.UPGRADE, []).message() == ""


def test_pins_need_a_request_and_are_dequeued_together() -> None:
    state = grid(WIDGET, PINNED)
    state.replace_pins([Pin(PINNED.id, PinKind.GATING, "winget", "1.*")], None)

    split = state.eligible(Step.PIN, [WIDGET, FOUND])
    assert [p.name for p in split.chosen] == ["Widget"]
    assert [s.reason for s in split.skipped] == ["not installed"]
    state.queue_step(Step.PIN, [WIDGET], PinRequest(WIDGET, PinKind.BLOCKING))
    assert state.queue.pins()[0].kind is PinKind.BLOCKING
    both = [WIDGET, PINNED]
    state.queue_step(Step.PIN, both, PinRequest(WIDGET, PinKind.PINNING))
    assert {p.kind for p in state.queue.pins()} == {PinKind.PINNING}, "the newest pin wins"
    assert state.queue_step(Step.UNPIN, [WIDGET]).split.skipped[0].reason == "not pinned"
    result = state.dequeue([WIDGET, PINNED])
    assert result == 2
    assert len(state.queue) == 0


def test_refresh_drops_queued_steps_that_no_longer_apply() -> None:
    state = grid(WIDGET, GADGET)
    state.queue_step(Step.UPGRADE, [WIDGET])
    state.queue_step(Step.UNINSTALL, [GADGET])

    state.replace_installed([replace(WIDGET, available_version=None), GADGET])
    dropped = state.revalidate_queue()

    assert [(p.id, step) for p, step in dropped] == [(WIDGET.id, Step.UPGRADE)]
    assert state.queued(GADGET) == "Uninstall"


def test_search_versions_fill_in_and_stale_ones_drop() -> None:
    state = grid()
    state.type = TypeFilter.ALL
    state.query = "tool"
    bare = replace(FOUND, available_version=None)
    state.replace_found("tool", [bare])
    state.versions_pending.add(bare.id)

    assert state.available(bare) == "…"
    assert state.fill_versions("other", {bare.id: "3.0"}) == []
    changed = state.fill_versions("tool", {bare.id: "3.0"})
    assert [p.available_version for p in changed] == ["3.0"]
    assert state.available(state.found[0]) == "3.0"


def test_network_results_join_the_current_search_only() -> None:
    state = grid()
    state.type = TypeFilter.AVAILABLE
    state.query = "tool"
    state.replace_found("tool", [FOUND])
    remote = package("Fabrikam.ToolStore", installed=None, source="msstore")

    assert state.add_found("other", [remote]) == []
    assert state.add_found("tool", [remote, FOUND]) == [remote]
    assert state.visible() == [FOUND, remote]


def test_targets_fall_back_to_the_highlighted_row() -> None:
    state = grid(WIDGET, GADGET)

    assert state.targets(GADGET) == [GADGET]
    assert state.targets(None) == []
    state.selection.toggle(WIDGET.id)
    assert state.targets(GADGET) == [WIDGET]
    assert state.summary() == "1 Selected · 0 Queued"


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


def test_each_type_keeps_its_own_filter_text_and_search() -> None:
    state = grid(WIDGET)
    state.type = TypeFilter.AVAILABLE
    state.query = "tool"
    assert state.replace_found("tool", [FOUND])

    state.type = TypeFilter.ALL
    assert state.query == "", "All starts with its own empty text"
    assert state.visible() == [], "and shows nothing Available found"
    state.type = TypeFilter.INSTALLED
    assert state.visible() == [WIDGET], "Installed is not filtered by Available's text"
    state.type = TypeFilter.AVAILABLE
    assert state.visible() == [FOUND]


def test_a_late_result_lands_on_the_type_that_searched() -> None:
    state = grid()
    state.type = TypeFilter.AVAILABLE
    state.query = "tool"
    state.start_search("tool")
    state.type = TypeFilter.ALL

    assert state.replace_found("tool", [FOUND], TypeFilter.AVAILABLE)

    assert state.visible() == [], "All did not ask for it"
    assert state.search_of(TypeFilter.AVAILABLE).search is Load.LOADED
    assert state.search is Load.IDLE


def test_rows_another_search_keeps_stay_in_view_and_in_the_queue() -> None:
    state = grid()
    state.type = TypeFilter.AVAILABLE
    state.query = "tool"
    state.replace_found("tool", [FOUND])
    state.queue_step(Step.INSTALL, [FOUND])

    state.type = TypeFilter.ALL
    assert state.visible() == [FOUND], "a queued row shows on every type that includes it"
    assert state.revalidate_queue() == []


def test_toggle_pin_keeps_a_queued_kind_and_names_pinned_rows() -> None:
    state = grid()
    state.add_step(Step.PIN, [WIDGET], PinRequest(WIDGET, PinKind.BLOCKING))

    queued = state.toggle_pin([WIDGET, PINNED])

    assert [pin.kind for pin in state.queue.pins()] == [PinKind.BLOCKING]
    assert [skip.package for skip in queued.split.skipped] == [PINNED]


def test_pin_split_pins_only_the_unpinned_targets() -> None:
    state = grid(WIDGET, PINNED)

    split = state.pin_split([WIDGET, PINNED])

    assert split.chosen == [WIDGET]
    assert split.skipped[0].reason.startswith("already pinned")
    assert state.pin_split([PINNED]).chosen == [PINNED], "all pinned: unpin or change"


def test_only_pinned_rows_the_step_newly_fits_need_confirming() -> None:
    current = package("Contoso.Latest", available=None, pinned=True)
    state = grid(WIDGET, PINNED, current)
    rows = [WIDGET, PINNED, current]

    assert state.unconfirmed(Step.UPGRADE, rows) == [PINNED], "an up-to-date row is skipped"
    assert state.unconfirmed(Step.UNINSTALL, rows) == [PINNED, current]
    assert state.unconfirmed(Step.UNPIN, rows) == []
    state.queue_step(Step.UPGRADE, [PINNED])
    assert state.unconfirmed(Step.UPGRADE, rows) == [], "confirmed when it was queued"


def test_skipping_pinned_rows_queues_the_rest_and_names_them() -> None:
    state = grid(WIDGET, PINNED)

    queued = state.skip_pinned(Step.UPGRADE, [WIDGET, PINNED], [PINNED])

    assert queued.added == [WIDGET]
    assert queued.message() == (
        f"Queued Upgrade for 1 package. Skips 1 of 2 selected: {PINNED.name} (pinned)."
    )


def test_likely_requests_are_the_queue_then_updates_and_installs_of_selected_rows() -> None:
    state = grid(
        package("Contoso.Queued"),
        package("Contoso.Update"),
        package("Contoso.Current", available=None),
        package("Contoso.Other"),
        package("Contoso.Store", source="msstore"),
    )
    state.queue_step(Step.UNINSTALL, state.rows()[:1])
    for package_id in ("Contoso.Queued", "Contoso.Update", "Contoso.Current", "Contoso.Store"):
        state.selection.toggle(package_id)

    likely = [(r.package.id, r.action) for r in state.likely_requests()]

    assert likely == [("Contoso.Queued", Action.UNINSTALL), ("Contoso.Update", Action.UPGRADE)]


def test_read_ahead_guesses_are_limited() -> None:
    state = grid(*(package(f"Contoso.Item{n}") for n in range(READ_AHEAD + 5)))
    state.selection.select_all(state.rows())

    assert len(state.likely_requests()) == READ_AHEAD
