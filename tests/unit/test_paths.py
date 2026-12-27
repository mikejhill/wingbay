"""File locations: XDG-style folders and the one-time move from %APPDATA%."""

from __future__ import annotations

from pathlib import Path

import pytest

from wingbay.settings import AppPaths


def test_defaults_are_xdg_folders_in_the_profile(tmp_path: Path) -> None:
    paths = AppPaths.resolve(env={}, home=tmp_path)

    assert paths.config_file == tmp_path / ".config" / "wingbay" / "config.toml"
    assert paths.logs_dir == tmp_path / ".local" / "state" / "wingbay" / "logs"
    assert paths.legacy_config is None, "no APPDATA means no old settings file to look for"


def test_absolute_xdg_variables_win(tmp_path: Path) -> None:
    env = {"XDG_CONFIG_HOME": str(tmp_path / "cfg"), "XDG_STATE_HOME": str(tmp_path / "st")}

    paths = AppPaths.resolve(env=env, home=tmp_path / "home")

    assert paths.config_dir == tmp_path / "cfg" / "wingbay"
    assert paths.state_dir == tmp_path / "st" / "wingbay"


@pytest.mark.parametrize("value", ["relative/dir", ""])
def test_relative_or_empty_xdg_variables_are_ignored(tmp_path: Path, value: str) -> None:
    paths = AppPaths.resolve(env={"XDG_CONFIG_HOME": value}, home=tmp_path)

    assert paths.config_dir == tmp_path / ".config" / "wingbay"


def legacy_setup(tmp_path: Path) -> tuple[AppPaths, Path]:
    appdata = tmp_path / "Roaming"
    legacy = appdata / "Wingbay" / "config.toml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('[ui]\ntheme = "light"\n', encoding="utf-8")
    return AppPaths.resolve(env={"APPDATA": str(appdata)}, home=tmp_path), legacy


def test_old_settings_move_once_and_the_old_folder_goes(tmp_path: Path) -> None:
    paths, legacy = legacy_setup(tmp_path)

    message = paths.migrate_legacy()

    assert message is not None
    assert str(paths.config_file) in message
    assert paths.config_file.read_text(encoding="utf-8") == '[ui]\ntheme = "light"\n'
    assert not legacy.parent.exists(), "the emptied Wingbay folder is removed"
    assert paths.migrate_legacy() is None, "a second start has nothing to move"


def test_existing_new_settings_are_never_overwritten(tmp_path: Path) -> None:
    paths, legacy = legacy_setup(tmp_path)
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text("# mine\n", encoding="utf-8")

    assert paths.migrate_legacy() is None
    assert paths.config_file.read_text(encoding="utf-8") == "# mine\n"
    assert legacy.exists(), "the old file stays for the user to merge"


def test_other_files_keep_the_old_folder(tmp_path: Path) -> None:
    paths, legacy = legacy_setup(tmp_path)
    (legacy.parent / "notes.txt").write_text("x", encoding="utf-8")

    assert paths.migrate_legacy() is not None
    assert (legacy.parent / "notes.txt").exists()


def test_a_failed_move_is_reported_and_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths, legacy = legacy_setup(tmp_path)

    def refuse(*_args: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr("wingbay.settings.paths.shutil.move", refuse)

    message = paths.migrate_legacy()

    assert message is not None
    assert message.startswith("Could not move settings")
    assert legacy.exists()
