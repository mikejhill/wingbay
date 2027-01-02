"""Small widgets shared by the screens."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, Final, Protocol, Self, override, runtime_checkable

from rich.cells import cell_len
from rich.text import Text, TextType
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Center, Vertical
from textual.content import Content
from textual.geometry import Size
from textual.message import Message
from textual.scrollbar import ScrollBarRender
from textual.widgets import DataTable, Input, ProgressBar, RichLog, Static
from textual.widgets.data_table import ColumnKey, CursorType, RowKey

from wingbay.shared import DisplayText

if TYPE_CHECKING:
    from textual.app import App
    from textual.screen import Screen
    from textual.timer import Timer

# A flexible column never shrinks below this, so a name stays recognizable.
MIN_FLEX: Final = 12


# A wait shorter than this shows no moving bar, so quick reads do not flicker.
LOADING_DELAY: Final = 0.3


# How long a message stays on the message line, unless a key clears it first.
MESSAGE_SECONDS: Final = 6.0


class MessageLine(Static):
    """One line above the bottom bars for routine messages (UX-35).

    It sits on the notification layer, so showing it never moves anything; it
    covers the line just above the key bar (on the grid, the package line). A new
    message replaces the last one, and the next key or a few seconds clear it.
    """

    DEFAULT_CSS = """
    MessageLine {
        layer: _toastrack;
        dock: bottom;
        width: 100%;
        height: 1;
        margin-bottom: 1;
        padding: 0 2;
        display: none;
        text-wrap: nowrap;
        text-overflow: ellipsis;
        background: $primary-muted;
        color: $foreground;
    }
    MessageLine.-warning {
        background: $warning-muted;
    }
    """

    def __init__(self) -> None:
        super().__init__("", markup=False, id="message-line")
        self._timer: Timer | None = None
        # Every message this line showed, oldest first.
        self.said: list[str] = []

    def say(self, text: str, *, warning: bool = False) -> None:
        """Show ``text`` in place of any earlier message."""
        text = DisplayText.clean(text, limit=500)
        self.said.append(text)
        self.update(text)
        self.set_class(warning, "-warning")
        self.display = True
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.set_timer(MESSAGE_SECONDS, self.clear)

    def clear(self) -> None:
        """Hide the message."""
        self.display = False
        self.update("")

    @property
    def text(self) -> str:
        """The message shown, or empty."""
        return str(self.render()) if self.display else ""

    @staticmethod
    def of(screen: Screen[object]) -> MessageLine:
        """The screen's message line, added the first time it is needed."""
        found = screen.query(MessageLine)
        if found:
            return found.first()
        line = MessageLine()
        screen.mount(line)
        return line


def say(app: App[Any], text: str, *, warning: bool = False) -> None:
    """Show a routine message on the current screen's message line (UX-35)."""
    MessageLine.of(app.screen).say(text, warning=warning)


class LoadingBar(ProgressBar):
    """A bar that moves while something is being read (UX-54).

    It appears only once the wait has lasted ``LOADING_DELAY``. With Textual's
    animations turned off, it is a still, full bar.
    """

    DEFAULT_CSS = """
    LoadingBar {
        display: none;
    }
    LoadingBar.-moving {
        display: block;
    }
    """

    def __init__(self, *, id: str | None = None) -> None:  # noqa: A002 - Textual's name for it
        super().__init__(total=None, show_percentage=False, show_eta=False, id=id)
        self._delay: Timer | None = None

    @property
    def moving(self) -> bool:
        """Whether the bar shows."""
        return self.has_class("-moving")

    def start(self) -> None:
        """Show the bar after a short wait."""
        if self._delay is None:
            self._delay = self.set_timer(LOADING_DELAY, lambda: self.add_class("-moving"))

    def stop(self) -> None:
        """Hide the bar at once."""
        if self._delay is not None:
            self._delay.stop()
            self._delay = None
        self.remove_class("-moving")


class LoadingPanel(Vertical):
    """What a list without rows is waiting for, with a moving bar, in the middle of the list."""

    DEFAULT_CSS = """
    LoadingPanel {
        width: auto;
        height: auto;
        padding: 1 3;
        background: $panel;
        display: none;
    }
    LoadingPanel Static {
        width: auto;
        height: 1;
    }
    LoadingPanel Center {
        width: 100%;
        height: 1;
        margin-top: 1;
    }
    """

    def __init__(self, text: str | None, *, id: str | None = None) -> None:  # noqa: A002 - Textual's name for it
        super().__init__(id=id)
        self._text = text

    @override
    def compose(self) -> ComposeResult:
        """Lay out the text and the bar under it."""
        yield Static(self._text or "", markup=False)
        with Center():
            yield LoadingBar()

    def on_mount(self) -> None:
        """Show the text it was made with."""
        self.show(self._text)

    def show(self, text: str | None) -> None:
        """Say ``text`` while waiting; None hides the panel."""
        self.display = text is not None
        self.query_one(Static).update(text or "")
        bar = self.query_one(LoadingBar)
        if text is None:
            bar.stop()
        else:
            bar.start()

    @property
    def text(self) -> str | None:
        """What it is waiting for, or None when hidden."""
        return str(self.query_one(Static).render()) if self.display else None


class TitleBar(Static):
    """One fixed line with the app title and sub-title; no icon, not clickable."""

    DEFAULT_CSS = """
    TitleBar {
        dock: top;
        width: 100%;
        height: 1;
        content-align: center middle;
        text-wrap: nowrap;
        text-overflow: ellipsis;
        background: $panel;
        color: $foreground;
    }
    """

    def on_mount(self) -> None:
        """Follow the app's title and sub-title."""
        self.watch(self.app, "title", self._refresh_title)
        self.watch(self.app, "sub_title", self._refresh_title)

    def _refresh_title(self) -> None:
        self.update(self.text(self.app.title, self.app.sub_title))

    @staticmethod
    def text(title: str, sub_title: str) -> Content:
        """The bar's text: a bold title, then the sub-title when there is one."""
        content = Content.styled(title, "bold")
        if sub_title:
            content = Content.assemble(content, " — ", Content.styled(sub_title, "$text-muted"))
        return content


class ColumnFit:
    """Column widths from content: short columns fit their text, flexible ones fill the rest."""

    @staticmethod
    def widths(
        natural: Sequence[int], weights: Sequence[int], room: int, *, floor: int = MIN_FLEX
    ) -> list[int]:
        """Text widths for columns that want ``natural`` cells, within ``room`` cells.

        Columns with weight 0 always get their natural width. Columns with a
        positive weight share what is left: extra room is split by weight, and
        when room is short they shrink, the widest first, never below ``floor``
        (or their natural width, when that is smaller).
        """
        widths = list(natural)
        flex = [i for i, weight in enumerate(weights) if weight > 0]
        if not flex:
            return widths
        left = room - sum(n for n, weight in zip(natural, weights, strict=True) if weight <= 0)
        wanted = sum(natural[i] for i in flex)
        if left >= wanted:
            ColumnFit._share(widths, flex, weights, left - wanted)
            return widths
        floors = {i: min(natural[i], floor) for i in flex}
        left = max(left, sum(floors.values()))
        pending = sorted(flex, key=lambda i: natural[i])
        # The narrowest columns keep their text while it fits a fair share.
        while pending and natural[pending[0]] <= left // len(pending):
            index = pending.pop(0)
            left -= natural[index]
        for index in pending:
            widths[index] = floors[index]
        ColumnFit._share(widths, pending, weights, left - sum(floors[i] for i in pending))
        return widths

    @staticmethod
    def _share(widths: list[int], columns: list[int], weights: Sequence[int], extra: int) -> None:
        """Add ``extra`` cells to ``columns`` by weight; the last takes the remainder."""
        if not columns or extra <= 0:
            return
        total = sum(weights[i] for i in columns)
        given = 0
        for index in columns:
            share = extra * weights[index] // total
            widths[index] += share
            given += share
        widths[columns[-1]] += extra - given


class FitTable(DataTable[str]):
    """A table whose columns fit their content and whose flexible columns fill the width.

    It refits after rows are added or cells change, and when it is resized,
    so a status that grows from ``queued`` to ``running…`` is never cut.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("j", "cursor_down", "Next Row", show=False),
        Binding("k", "cursor_up", "Previous Row", show=False),
        Binding("g", "scroll_top", "First Row", show=False),
        Binding("G", "scroll_bottom", "Last Row", show=False),
    ]

    def __init__(  # noqa: PLR0913 - mirrors the DataTable options the screens use
        self,
        *,
        flex: Mapping[str, int] | None = None,
        minimums: Mapping[str, int] | None = None,
        floor: int = MIN_FLEX,
        cursor_type: CursorType = "row",
        zebra_stripes: bool = False,
        show_header: bool = True,
        id: str | None = None,  # noqa: A002 - Textual's name for it
        classes: str | None = None,
    ) -> None:
        super().__init__(
            cursor_type=cursor_type,
            zebra_stripes=zebra_stripes,
            show_header=show_header,
            id=id,
            classes=classes,
        )
        self.flex: dict[str, int] = dict(flex or {})
        self.minimums: dict[str, int] = dict(minimums or {})
        # Flexible columns never shrink below this many cells.
        self.floor = floor
        self._fit_pending = False

    @override
    def add_row(
        self,
        *cells: str,
        height: int | None = 1,
        key: str | None = None,
        label: TextType | None = None,
    ) -> RowKey:
        row = super().add_row(*cells, height=height, key=key, label=label)
        self.refit()
        return row

    @override
    def update_cell(
        self,
        row_key: RowKey | str,
        column_key: ColumnKey | str,
        value: str,
        *,
        update_width: bool = False,
    ) -> None:
        super().update_cell(row_key, column_key, value, update_width=update_width)
        self.refit()

    @override
    def clear(self, columns: bool = False) -> Self:
        super().clear(columns)
        self.refit()
        return self

    def on_resize(self, _event: events.Resize) -> None:
        """Refit to the new width."""
        self.fit()

    def on_show(self) -> None:
        """Refit when a hidden tab comes back on screen."""
        self.refit()

    def refit(self) -> None:
        """Fit the columns once the current batch of changes is done."""
        if not self._fit_pending and self.is_mounted:
            self._fit_pending = True
            self.call_later(self.fit)

    def natural_widths(self) -> list[int]:
        """The cells each column needs to show its label and every value in full."""
        widths: list[int] = []
        for column in self.ordered_columns:
            values = (self._width_of(value) for value in self.get_column(column.key))
            key = str(column.key.value)
            widths.append(max(self.minimums.get(key, 0), column.label.cell_len, *values, 0))
        return widths

    def room(self) -> int:
        """Cells available for column text, after padding and a needed scrollbar."""
        columns = len(self.columns)
        header = self.header_height if self.show_header else 0
        scrollbar = (
            self.styles.scrollbar_size_vertical if self.row_count + header > self.size.height else 0
        )
        padding = 2 * self.cell_padding * columns
        return self.size.width - scrollbar - padding

    def fit(self) -> None:
        """Set every column's width from its content and the table's width now."""
        self._fit_pending = False
        columns = self.ordered_columns
        if not columns or self.size.width <= 0:
            return
        weights = [self.flex.get(str(column.key.value), 0) for column in columns]
        widths = ColumnFit.widths(self.natural_widths(), weights, self.room(), floor=self.floor)
        if all(not c.auto_width and c.width == w for c, w in zip(columns, widths, strict=True)):
            return
        for column, width in zip(columns, widths, strict=True):
            column.width = width
            column.auto_width = False
        # DataTable caches rendered rows by width; drop them so the new widths show.
        self._clear_caches()
        total = sum(column.get_render_width(self) for column in columns)
        self.virtual_size = Size(total, self.virtual_size.height)
        self.refresh()

    @staticmethod
    def _width_of(value: object) -> int:
        return value.cell_len if isinstance(value, Text) else cell_len(str(value))


@runtime_checkable
class Interruptible(Protocol):
    """A screen with work that Ctrl+C can interrupt; the app finds it without importing it."""

    def interrupt(self) -> None:
        """End the work as soon as it is safe."""


class SolidScrollBar(ScrollBarRender):
    """A scrollbar of whole cells in two colors: the bar and its track.

    Textual ends the bar with part-cell glyphs. A terminal that adjusts text
    with low contrast can recolor those glyphs, which left stray lighter and
    white pieces in the bar.
    """

    VERTICAL_BARS: ClassVar[list[str]] = [" "] * 8
    HORIZONTAL_BARS: ClassVar[list[str]] = [" "] * 8


class LiveLog(RichLog):
    """A log that follows new lines only while it is scrolled to the end."""

    def __init__(self, *, id: str | None = None) -> None:  # noqa: A002 - Textual's name for it
        super().__init__(id=id, wrap=True, markup=False, max_lines=20_000, auto_scroll=False)
        self.following = True

    def add(self, line: str) -> None:
        """Add ``line``, and show it unless the user has scrolled up."""
        self.write(line, scroll_end=self.following)
        if self.following:
            # A busy app can lay the line out after write's own scroll ran; end again then.
            self.call_after_refresh(self._end_if_following)

    def _end_if_following(self) -> None:
        """Scroll to the end, unless the user scrolled up meanwhile."""
        if self.following:
            self.scroll_end(animate=False)

    @override
    def action_scroll_end(self) -> None:
        """Go to the end and follow again, at once.

        Textual animates the End key toward the end as it was at the key press, so
        lines that arrive meanwhile would leave the log short of its end.
        """
        self.following = True
        self.scroll_end(animate=False)

    @override
    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if new_value >= self.max_scroll_y:
            self.following = True
        elif new_value < old_value:
            self.following = False

    @on(events.Resize)
    def _stay_at_end(self) -> None:
        """Stay at the end when the size changes while following."""
        if self.following:
            self.scroll_end(animate=False)


class FilterInput(Input):
    """The text filter: Up and Down leave it for the grid and move one row there."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("down", "leave(1)", "Next Row", show=False),
        Binding("up", "leave(-1)", "Previous Row", show=False),
    ]

    class Leave(Message):
        """Asks the screen to focus the grid and move its cursor by ``step`` rows."""

        def __init__(self, step: int) -> None:
            super().__init__()
            self.step = step

    def action_leave(self, step: int) -> None:
        """Hand Up or Down to the grid."""
        self.post_message(self.Leave(step))


class PackageTable(FitTable):
    """Package list: Enter opens Review for the queue, and Left and Right switch the type.

    Shift+Left and Shift+Right scroll a grid wider than the terminal.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "select_cursor", "Review"),
        Binding("right", "screen.cycle_type(1)", "Next Type", show=False),
        Binding("left", "screen.cycle_type(-1)", "Previous Type", show=False),
        Binding("shift+right", "cursor_right", "Scroll Right", show=False),
        Binding("shift+left", "cursor_left", "Scroll Left", show=False),
    ]


class PlanTable(FitTable):
    """Plan list on Review: Enter runs the plan."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "Run")]
