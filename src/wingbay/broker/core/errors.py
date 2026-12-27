"""Errors raised when the broker breaks its protocol."""

from __future__ import annotations

from wingbay.runs import BrokerError


class ProtocolError(BrokerError):
    """A broker message or plan broke the protocol rules."""
