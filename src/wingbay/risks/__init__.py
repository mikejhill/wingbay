"""Risks: WinGet settings that weaken its checks, and what the user accepted."""

from wingbay.risks.acknowledgement_file import AcknowledgementFile
from wingbay.risks.errors import SettingsUnreadableError
from wingbay.risks.models import RiskySetting
from wingbay.risks.ports import Acknowledgements, SettingsProbe
from wingbay.risks.winget_settings import WingetSettingsProbe

__all__ = [
    "AcknowledgementFile",
    "Acknowledgements",
    "RiskySetting",
    "SettingsProbe",
    "SettingsUnreadableError",
    "WingetSettingsProbe",
]
