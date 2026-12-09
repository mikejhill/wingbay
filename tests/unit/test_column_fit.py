"""Column widths from content: short columns fit, flexible columns fill or shrink."""

from __future__ import annotations

from wingbay.tui.widgets import ColumnFit


def test_without_flexible_columns_every_column_keeps_its_width() -> None:
    assert ColumnFit.widths([3, 8, 5], [0, 0, 0], room=100) == [3, 8, 5]


def test_extra_room_goes_to_flexible_columns_by_weight() -> None:
    assert ColumnFit.widths([4, 10, 6], [0, 1, 3], room=40) == [4, 15, 21]


def test_exact_room_changes_nothing() -> None:
    assert ColumnFit.widths([4, 10, 6], [0, 1, 1], room=20) == [4, 10, 6]


def test_short_room_shrinks_the_widest_flexible_column_first() -> None:
    widths = ColumnFit.widths([7, 8, 40], [0, 1, 1], room=40, floor=5)
    assert widths == [7, 8, 25], "the short flexible column keeps its text"


def test_flexible_columns_never_shrink_below_the_floor() -> None:
    widths = ColumnFit.widths([7, 30, 40], [0, 1, 1], room=10, floor=12)
    assert widths == [7, 12, 12]
    assert ColumnFit.widths([7, 4, 40], [0, 1, 1], room=10, floor=12)[1] == 4
