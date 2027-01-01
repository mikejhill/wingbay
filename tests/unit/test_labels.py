"""Every label, heading, column header, key description, and status value is Title Case."""

from __future__ import annotations

import pytest
from textual.app import App
from textual.binding import Binding
from textual.widget import Widget

from tests.support.sentence_case import SentenceCase
from tests.support.title_case import TitleCase
from wingbay import labels, messages
from wingbay.packages import Action, Package
from wingbay.pins import Pin, PinKind
from wingbay.planning import Privilege, Step
from wingbay.runs import ItemStatus
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import LOCAL_SOURCE, GridState, RowState, TypeFilter
from wingbay.tui.screens import main, review, run, summary
from wingbay.tui.screens.broker import BrokerDialog
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.screens.help import GLOBAL, KEYS, HelpScreen
from wingbay.tui.screens.history import HistoryLogScreen, HistoryScreen
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.screens.pin import MEANINGS, PinDialog
from wingbay.tui.screens.pinned import ConfirmPinned
from wingbay.tui.screens.risk import RiskDialog
from wingbay.tui.screens.settings import SettingsScreen
from wingbay.tui.widgets import FitTable, PackageTable, PlanTable

# LogScreen is left out until its bindings are made Title Case with its other changes.
WITH_BINDINGS: tuple[type[Widget | App[int]], ...] = (
    WingbayApp,
    main.MainScreen,
    review.ReviewScreen,
    run.RunScreen,
    summary.SummaryScreen,
    LogScreen,
    HelpScreen,
    PinDialog,
    ConfirmPinned,
    ConfirmUninstall,
    BrokerDialog,
    RiskDialog,
    HistoryScreen,
    HistoryLogScreen,
    PackageTable,
    PlanTable,
)
COLUMN_SETS = {
    "main": main.COLUMNS,
    "review": review.COLUMNS,
    "run": run.COLUMNS,
    "summary": summary.COLUMNS,
}


def registry() -> dict[str, str]:
    """Every string in ``wingbay.labels``, including column header tuples."""
    found: dict[str, str] = {}
    for name, value in vars(labels).items():
        if not name.isupper():
            continue
        if isinstance(value, str):
            found[name] = value
        elif isinstance(value, tuple):
            found.update({f"{name}[{i}]": str(v) for i, v in enumerate(value)})
        elif isinstance(value, dict):
            found.update({f"{name}[{k}]": str(v) for k, v in value.items()})
    return found


@pytest.mark.parametrize(
    "label",
    [
        "Broker Ready: One UAC Prompt per Run",
        "Run as User",
        "Copy Command",
        "Yes, Uninstall",
        "Broker Outdated: Run 'wingbay broker install'",
        "{pins}  ·  {selected} Selected  ·  p or Enter Changes the Pin",
        "What It Is For",
    ],
)
def test_title_case_accepts(label: str) -> None:
    assert TitleCase.problems(label) == []


@pytest.mark.parametrize(
    ("label", "wrong"),
    [
        ("broker ready", ["broker", "ready"]),
        ("Copy winget command", ["winget", "command"]),
        ("Run As User", ["As"]),
        ("One by one", ["one"]),
        ("Status: ready", ["ready"]),
        ("What it is for", ["it", "is", "for"]),
    ],
)
def test_title_case_rejects(label: str, wrong: list[str]) -> None:
    assert TitleCase.problems(label) == wrong


def test_title_case_capitalizes_a_minor_word_at_either_end() -> None:
    assert TitleCase.problems("the Plan") == ["the"]
    assert TitleCase.problems("What to Look for") == ["for"]


@pytest.mark.parametrize(("name", "label"), registry().items(), ids=list(registry()))
def test_registry_labels_are_title_case(name: str, label: str) -> None:
    assert TitleCase.problems(label) == [], f"labels.{name} = {label!r}"


@pytest.mark.parametrize("owner", WITH_BINDINGS, ids=lambda o: o.__name__)
def test_key_descriptions_are_title_case(owner: type[Widget | App[int]]) -> None:
    for binding in owner.BINDINGS:
        assert isinstance(binding, Binding)
        assert TitleCase.problems(binding.description) == [], (
            f"{owner.__name__}: {binding.key} -> {binding.description!r}"
        )


@pytest.mark.parametrize("name", COLUMN_SETS)
def test_column_headers_are_title_case(name: str) -> None:
    for label, key in COLUMN_SETS[name]:
        assert TitleCase.problems(label) == [], f"{name} column {key}: {label!r}"


def test_type_kind_and_action_labels_are_title_case() -> None:
    names = [kind.label for kind in TypeFilter] + [kind.label for kind in PinKind]
    names += [action.label for action in Action] + [step.label for step in Step]
    assert [n for n in names if TitleCase.problems(n)] == []


def test_status_values_in_tui_cells_are_title_case() -> None:
    values = [str(state) for state in RowState] + [str(p) for p in Privilege]
    values += [*run.STATUS_TEXT.values(), LOCAL_SOURCE, labels.PIN_ROUTE]
    assert [v for v in values if TitleCase.problems(v)] == []
    assert set(run.STATUS_TEXT) == set(ItemStatus), "every run status has a display value"


@pytest.mark.parametrize(
    ("value", "wrong"),
    [("unknown ver", ["unknown", "ver"]), ("running…", ["running"]), ("May prompt", ["prompt"])],
)
def test_title_case_rejects_lowercase_status_values(value: str, wrong: list[str]) -> None:
    assert TitleCase.problems(value) == wrong


def test_sentence_capitalizes_the_first_letter() -> None:
    assert labels.sentence("installer requires elevation") == "Installer requires elevation"
    assert labels.sentence("") == ""


def test_counted_pluralizes() -> None:
    assert labels.counted(1, "Package") == "1 Package"
    assert labels.counted(3, "Package") == "3 Packages"


def test_queue_cells_join_title_case_steps_in_run_order() -> None:
    state = GridState()
    pinned = Package("Contoso.Widget", "Widget", "1.0", "2.0", "winget", pinned=True)
    state.replace_installed([pinned])
    state.replace_pins([Pin(pinned.id, PinKind.BLOCKING, "winget")], None)
    state.queue_step(Step.UPGRADE, [pinned])
    assert state.queued(pinned) == "", "a Blocking pin refuses the upgrade alone"
    state.queue_step(Step.UNPIN, [pinned])
    state.queue_step(Step.UPGRADE, [pinned])

    assert state.queued(pinned) == "Unpin, Upgrade"
    assert TitleCase.problems(state.queued(pinned)) == []
    assert TitleCase.problems(state.summary()) == []


def test_type_bar_items_are_title_case() -> None:
    items = [labels.TYPE_COUNTED.format(key=k.key, label=k.label, count=3) for k in TypeFilter]
    assert [i for i in items if TitleCase.problems(i)] == []
    assert items[-1] == "5 All (3)"


@pytest.mark.parametrize("line", MEANINGS.splitlines())
def test_pin_kind_meanings_are_sentences(line: str) -> None:
    assert line[0].isupper()
    assert line.endswith(".")


@pytest.mark.parametrize("name", [n for n in vars(messages) if n.isupper()])
def test_messages_are_in_sentence_case(name: str) -> None:
    value = getattr(messages, name)
    for text in value if isinstance(value, tuple) else (str(value),):
        assert SentenceCase.problems(text) == [], f"messages.{name} = {text!r}"


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("Type to Search Available Packages (/)", ["Search", "Available", "Packages"]),
        ("filter by name or ID", ["filter"]),
        ("Press Ctrl+C again to quit. Then wait.", []),
    ],
)
def test_sentence_case_rejects_title_case(text: str, wrong: list[str]) -> None:
    assert SentenceCase.problems(text) == wrong


SCREENS: dict[str, type[Widget]] = {
    "MainScreen": main.MainScreen,
    "ReviewScreen": review.ReviewScreen,
    "RunScreen": run.RunScreen,
    "SummaryScreen": summary.SummaryScreen,
    "LogScreen": LogScreen,
    "HistoryScreen": HistoryScreen,
    "SettingsScreen": SettingsScreen,
}
# Keys Help names in words, and the binding names they stand for.
NAMED = {
    ",": "comma",
    "Space": "space",
    "Enter": "enter",
    "Escape": "escape",
    "Backspace": "backspace",
    "Tab": "tab",
    "Shift+Tab": "shift+tab",
    "Left": "left",
    "Right": "right",
    "Up": "up",
    "Down": "down",
    "End": "end",
    "Ctrl+C": "ctrl+c",
    "/": "slash",
    "?": "question_mark",
}
# Keys a widget on the screen handles rather than the screen itself.
WIDGET_KEYS = {"left", "right", "up", "down", "end", "tab", "shift+tab"}


def bound_keys(*owners: type[Widget | App[int]]) -> set[str]:
    keys: set[str] = set()
    for owner in owners:
        for binding in owner.BINDINGS:
            if isinstance(binding, Binding):
                keys.update(binding.key.split(","))
    return keys


@pytest.mark.parametrize("screen", sorted(KEYS))
def test_help_names_the_exact_key_each_screen_binds(screen: str) -> None:
    bound = bound_keys(SCREENS[screen], WingbayApp, PackageTable, FitTable)
    for keys, _does in [*KEYS[screen], *GLOBAL]:
        for key in keys.removesuffix(" twice").split(" / "):
            if key == "Same key again":
                continue
            name = NAMED.get(key, key)
            if name in WIDGET_KEYS or name.isdigit():
                continue
            assert name in bound, f"{screen}: Help shows {key!r}, which nothing binds"
