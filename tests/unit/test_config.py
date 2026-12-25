"""Settings: defaults, validation, and typo detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from wingbay.config import (
    EXAMPLE,
    TYPES,
    AcknowledgementFile,
    Settings,
    SettingsLoader,
    SettingsWriter,
    UiWriter,
)
from wingbay.core.router import UnknownRoutePolicy
from wingbay.exceptions import ConfigurationError
from wingbay.tui.model import TypeFilter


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
        ("[broker]\nsources = 'winget'", "list of source names"),
        ("[broker]\nsources = ['']", "list of source names"),
        ("[bridge]\nmodule_path = 5", "must be a string"),
    ],
)
def test_bad_settings_are_rejected(text: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        SettingsLoader.parse(text)


@pytest.mark.parametrize("value", ["'neon'", "5"])
def test_an_unknown_theme_falls_back_with_a_warning(value: str) -> None:
    settings = SettingsLoader.parse(f"[ui]\ntheme = {value}")

    assert settings.theme == "dark"
    assert settings.warnings == ("settings: theme must be one of dark, light, black; using dark",)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", '[ui]\ntheme = "black"\n'),
        ("[ui]", '[ui]\ntheme = "black"\n'),
        ("[ui]\ntheme = 'neon'", '[ui]\ntheme = "black"'),
        ('[ui] # look\n  theme="light"  # mine\n', '[ui] # look\n  theme="black"  # mine\n'),
        ("[routing]\r\nunknown = 'ask'", "[routing]\r\nunknown = 'ask'\r\n\r\n"
         '[ui]\r\ntheme = "black"\r\n'),
        ("[ui]\n\n[routing]\n# keep\n", '[ui]\ntheme = "black"\n\n[routing]\n# keep\n'),
        (EXAMPLE, EXAMPLE.replace('theme = "dark"', 'theme = "black"')),
    ],
    ids=["empty", "bare header", "bad theme", "comments", "crlf", "no theme key", "example"],
)  # fmt: skip
def test_saving_a_theme_changes_only_that_line(text: str, expected: str) -> None:
    assert UiWriter.updated(text, "theme", "black") == expected


@pytest.mark.parametrize("text", ['ui.theme = "dark"\n', 'ui = { theme = "dark" }\n'])
def test_a_theme_in_another_form_is_left_alone(text: str) -> None:
    with pytest.raises(ConfigurationError, match="there yourself"):
        UiWriter.updated(text, "theme", "black")


def test_a_saved_theme_is_loaded_next_time(tmp_path: Path) -> None:
    path = tmp_path / "new" / "config.toml"

    for theme in ("light", "black"):
        UiWriter.save("theme", theme, path)
        assert SettingsLoader.load(path).theme == theme

    assert [p.name for p in path.parent.iterdir()] == ["config.toml"], "no draft is left"


def test_a_failed_save_keeps_the_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[ui]\ntheme = "light"\n', encoding="utf-8")

    def refuse(_self: Path, _target: Path) -> Path:
        raise PermissionError

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(ConfigurationError, match=r"Cannot save ui\.theme"):
        UiWriter.save("theme", "black", path)

    assert SettingsLoader.load(path).theme == "light"
    assert [p.name for p in tmp_path.iterdir()] == ["config.toml"]


def test_an_invalid_file_is_never_rewritten(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("not = [valid", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="not valid TOML"):
        UiWriter.save("theme", "black", path)

    assert path.read_text(encoding="utf-8") == "not = [valid"


def test_the_default_type_is_saved_beside_the_theme(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[ui]\ntheme = "light"  # mine\n', encoding="utf-8")

    UiWriter.save("default_type", "upgrades", path)

    assert '"light"  # mine' in path.read_text(encoding="utf-8")
    settings = SettingsLoader.load(path)
    assert (settings.theme, settings.default_type) == ("light", "upgrades")


def test_an_unknown_default_type_warns_and_starts_on_installed() -> None:
    settings = SettingsLoader.parse('[ui]\ndefault_type = "updates"\n')

    assert settings.default_type == "installed"
    assert "default_type must be one of" in settings.warnings[0]


def test_saving_one_preference_keeps_another_that_is_wrong() -> None:
    text = '[ui]\ntheme = "neon"\n'

    assert UiWriter.updated(text, "default_type", "all") == (
        '[ui]\ndefault_type = "all"\ntheme = "neon"\n'
    )


def test_default_types_are_the_type_filters() -> None:
    assert tuple(kind.value for kind in TypeFilter) == TYPES


@pytest.mark.parametrize(
    ("table", "key", "value", "line"),
    [
        ("routing", "unknown", "ask", 'unknown = "ask"'),
        ("history", "keep", 500, "keep = 500"),
        ("logs", "keep", 100, "keep = 100"),
    ],
)
def test_any_setting_saves_in_place_and_keeps_comments(
    table: str, key: str, value: str | int, line: str
) -> None:
    text = EXAMPLE + "\n# a note of my own\n"

    updated = SettingsWriter.updated(text, table, key, value)

    assert line in updated
    assert "# a note of my own" in updated
    assert len(updated.splitlines()) == len(text.splitlines()), "only the one line changes"


def test_a_missing_table_is_added_at_the_end() -> None:
    assert SettingsWriter.updated('[ui]\ntheme = "dark"\n', "logs", "keep", 10) == (
        '[ui]\ntheme = "dark"\n\n[logs]\nkeep = 10\n'
    )


def test_a_key_the_app_does_not_own_cannot_be_saved() -> None:
    with pytest.raises(ConfigurationError, match="cannot be saved"):
        SettingsWriter.updated("", "broker", "sources", "winget")


@pytest.mark.parametrize("keep", ["0", "1001", "true", '"30"'])
def test_logs_keep_must_be_a_whole_number_in_range(keep: str) -> None:
    with pytest.raises(ConfigurationError, match=r"logs\.keep"):
        SettingsLoader.parse(f"[logs]\nkeep = {keep}\n")


def test_logs_keep_defaults_to_thirty_runs() -> None:
    assert SettingsLoader.parse("").logs_keep == 30
    assert SettingsLoader.parse("[logs]\nkeep = 5\n").logs_keep == 5


def test_clearing_acknowledgements_forgets_them(tmp_path: Path) -> None:
    store = AcknowledgementFile(tmp_path / "acknowledged.json")
    store.acknowledge(["LocalManifestFiles"])

    store.clear()
    store.clear()

    assert store.acknowledged() == frozenset()
