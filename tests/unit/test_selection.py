"""Multi-select rules, including the bulk-selection exclusions (UX-05)."""

from __future__ import annotations

from tests.support.builders import package
from wingbay.core.selection import Selection

PLAIN = package("Contoso.Plain")
PINNED = package("Contoso.Pinned", pinned=True)
UNKNOWN = package("Contoso.Mystery", installed="Unknown")
LESS_THAN = package("Contoso.Range", installed="< 2.0")
ALL = [PLAIN, PINNED, UNKNOWN, LESS_THAN]


def test_toggle_flips_and_reports_state() -> None:
    selection = Selection()

    assert selection.toggle(PLAIN.id) is True
    assert selection.toggle(PLAIN.id) is False
    assert PLAIN.id not in selection


def test_select_all_skips_pinned_and_unknown_versions() -> None:
    selection = Selection()

    selection.select_all(ALL)

    assert [p.id for p in selection.ordered(ALL)] == [PLAIN.id]


def test_pinned_packages_can_still_be_toggled_one_at_a_time() -> None:
    selection = Selection()

    selection.toggle(PINNED.id)

    assert PINNED.id in selection


def test_invert_flips_only_eligible_packages() -> None:
    selection = Selection([PINNED.id])

    selection.invert(ALL)

    assert set(selection.ordered(ALL)) == {PLAIN, PINNED}


def test_clear_visible_keeps_hidden_selections() -> None:
    selection = Selection([PLAIN.id, PINNED.id])

    selection.clear([PLAIN])

    assert len(selection) == 1
    assert PINNED.id in selection


def test_clear_everything() -> None:
    selection = Selection([PLAIN.id, PINNED.id])

    selection.clear()

    assert len(selection) == 0


def test_retain_drops_packages_that_disappeared() -> None:
    selection = Selection([PLAIN.id, "Contoso.Removed"])

    selection.retain([PLAIN.id])

    assert len(selection) == 1


def test_ordered_follows_list_order() -> None:
    selection = Selection([LESS_THAN.id, PLAIN.id])

    assert selection.ordered(ALL) == [PLAIN, LESS_THAN]
