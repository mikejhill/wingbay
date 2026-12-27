"""Pins: what WinGet supports, the rules a pin must meet, and WinGet's pin store."""

from wingbay.pins.commands import PinCommand
from wingbay.pins.errors import PinError
from wingbay.pins.models import RANGE_PATTERN, Pin, PinKind, PinOutcome, PinRules
from wingbay.pins.ports import PinStore
from wingbay.pins.winget_pins import WingetPins

__all__ = [
    "Pin",
    "PinCommand",
    "PinError",
    "PinKind",
    "PinOutcome",
    "PinRules",
    "PinStore",
    "RANGE_PATTERN",
    "WingetPins",
]
