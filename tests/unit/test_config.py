"""Settings: defaults, validation, and typo detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from wingbay.config import EXAMPLE, Settings, SettingsLoader
from wingbay.core.router import UnknownRoutePolicy
from wingbay.exceptions import ConfigurationError


def test_missing_default_file_gives_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    settings = SettingsLoader.load()

    assert settings == Settings()
    assert settings.path == tmp_path / "wingbay" / "config.toml"


def test_missing_explicit_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="does not exist"):
        SettingsLoader.load(tmp_path / "nope.toml")


def test_example_file_parses_to_defaults() -> None:
    assert SettingsLoader.parse(EXAMPLE) == Settings()


def test_values_are_read(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[routing]\nunknown = "ask"\n[ui]\ntheme = "light"\n'
        '[broker]\nsources = ["WinGet", "contoso-feed"]\n'
        '[bridge]\nmodule_path = "D:/modules/Microsoft.WinGet.Client.psd1"\n',
        encoding="utf-8",
    )

    settings = SettingsLoader.load(path)

    assert settings.unknown_route is UnknownRoutePolicy.ASK
    assert settings.theme == "light"
    assert settings.broker_sources == ("winget", "contoso-feed")
    assert settings.module_path == "D:/modules/Microsoft.WinGet.Client.psd1"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not = [valid", "not valid TOML"),
        ("[routng]\nunknown = 'user'", "unknown table"),
        ("[routing]\nunkown = 'user'", "unknown key"),
        ("routing = 3", "must be a table"),
        ("[routing]\nunknown = 'sometimes'", "unknown must be one of"),
        ("[ui]\ntheme = 'neon'", "theme must be one of"),
        ("[broker]\nsources = 'winget'", "list of source names"),
        ("[broker]\nsources = ['']", "list of source names"),
        ("[bridge]\nmodule_path = 5", "must be a string"),
    ],
)
def test_bad_settings_are_rejected(text: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        SettingsLoader.parse(text)
