"""CLI help and the values the CLI prints follow the interface casing rules."""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator

import pytest

from tests.support.title_case import TitleCase
from wingbay.cli import CliText, Parser
from wingbay.core.ports import BrokerState
from wingbay.models import ItemStatus
from wingbay.packages import Action
from wingbay.planning import Route
from wingbay.planning.models import RouteReason

# Words that must keep a fixed spelling inside help sentences.
FIXED: re.Pattern[str] = re.compile(r"\b(?:winget|powershell|uac|id|ids)\b")
# Quoted commands are shown as typed.
QUOTED: re.Pattern[str] = re.compile(r"'[^']*'")


def parsers() -> Iterator[tuple[str, argparse.ArgumentParser]]:
    """The top-level parser and every subcommand parser."""
    root = Parser.build()
    yield "wingbay", root
    for action in root._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub_name, sub in action.choices.items():
                assert isinstance(sub, argparse.ArgumentParser)
                yield f"wingbay {sub_name}", sub


def help_texts() -> Iterator[tuple[str, str]]:
    """Every help sentence and description, labeled by where it appears."""
    for name, parser in parsers():
        if parser.description is not None:
            yield f"{name} description", parser.description
        for action in parser._actions:
            if action.help is not None and action.help is not argparse.SUPPRESS:
                yield f"{name} {'/'.join(action.option_strings) or action.dest}", action.help
            if isinstance(action, argparse._SubParsersAction):
                for choice in action._choices_actions:
                    yield f"{name} {choice.dest}", str(choice.help)


HELP = dict(help_texts())


@pytest.mark.parametrize(("where", "text"), HELP.items(), ids=list(HELP))
def test_help_is_sentence_case(where: str, text: str) -> None:
    assert text[:1].isupper(), f"{where}: {text!r} starts in lowercase"
    assert text.endswith("."), f"{where}: {text!r} is a sentence and ends with a period"
    assert not FIXED.search(QUOTED.sub("", text)), (
        f"{where}: {text!r} spells a product name or acronym in lowercase"
    )


def test_help_section_headings_are_title_case() -> None:
    for name, parser in parsers():
        for group in parser._action_groups:
            assert group.title is not None
            assert TitleCase.problems(group.title) == [], f"{name}: {group.title!r}"
        assert parser.format_usage().startswith("Usage: "), name


VALUES = [
    *(str(s) for s in ItemStatus),
    *(str(s) for s in BrokerState),
    *(str(a) for a in Action),
    *(str(r) for r in Route),
]


@pytest.mark.parametrize("value", VALUES)
def test_printed_values_are_title_case(value: str) -> None:
    assert TitleCase.problems(CliText.value(value)) == []


@pytest.mark.parametrize("reason", [str(r) for r in RouteReason])
def test_printed_reasons_are_sentence_case(reason: str) -> None:
    assert CliText.sentence(reason)[:1].isupper()


def test_value_keeps_minor_words_inside_lowercase() -> None:
    assert CliText.value("unsupported on this system") == "Unsupported on This System"
