"""Every label, heading, column header, and key description is Title Case."""

from __future__ import annotations

import pytest
from textual.app import App
from textual.binding import Binding
from textual.widget import Widget

from tests.support.title_case import TitleCase
from wingbay import labels
from wingbay.core.pins import PinKind
from wingbay.models import Action
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import Tab
from wingbay.tui.screens import main, review, run, summary
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.screens.help import HelpScreen
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.screens.pin import ConfirmUnpin, PinDialog
from wingbay.tui.widgets import PackageTable, PlanTable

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
    ConfirmUnpin,
    ConfirmUninstall,
    PackageTable,
    PlanTable,
)
COLUMN_SETS = {
    "main": main.COLUMNS,
    "pins": main.PIN_COLUMNS,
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
    return found


@pytest.mark.parametrize(
    "label",
    [
        "Broker Ready: One UAC Prompt per Run",
        "Run as User",
        "Copy Command",
        "Yes, Uninstall (Y)",
        "{done} of {total} Finished",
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


def test_tab_kind_and_action_labels_are_title_case() -> None:
    names = [tab.label for tab in Tab] + [kind.label for kind in PinKind]
    names += [action.label for action in Action]
    assert [n for n in names if TitleCase.problems(n)] == []


def test_counted_pluralizes() -> None:
    assert labels.counted(1, "Package") == "1 Package"
    assert labels.counted(3, "Package") == "3 Packages"
