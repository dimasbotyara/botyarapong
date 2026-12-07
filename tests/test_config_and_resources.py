import json
import os
import re
import sys

import pygame
import pytest

import fonts
import main as app_main
import settings as settings_module
from settings import (
    APP_NAME,
    DEFAULT_SETTINGS,
    Settings,
    get_app_version,
    get_config_dir,
    get_resource_base_dir,
    resource_path,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestResourceResolution:
    def test_source_base_dir_independent_of_cwd(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert os.path.abspath(get_resource_base_dir()) == REPO_ROOT
        assert os.path.isfile(resource_path("fonts", "Inter", "Inter-Regular.ttf"))

    def test_pyinstaller_meipass_resolution(self, tmp_path, monkeypatch):
        bundle_dir = str(tmp_path / "meipass_bundle")
        monkeypatch.setattr(sys, "_MEIPASS", bundle_dir, raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        assert get_resource_base_dir() == bundle_dir
        assert resource_path("fonts", "Inter", "Inter-Regular.ttf") == os.path.join(
            bundle_dir, "fonts", "Inter", "Inter-Regular.ttf"
        )

    def test_frozen_without_meipass_uses_executable_dir(self, tmp_path, monkeypatch):
        fake_exe = tmp_path / "dist" / "botyarapong"
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(fake_exe))
        assert get_resource_base_dir() == str(tmp_path / "dist")

    def test_all_bundled_fonts_exist_and_load(self):
        pygame.font.init()
        try:
            assert fonts.FONT_PATHS, "FONT_PATHS must not be empty"
            for key, path in fonts.FONT_PATHS.items():
                assert os.path.isfile(path), f"Missing font {key}: {path}"
                with open(path, "rb") as f:
                    header = f.read(4)
                assert header in (b"\x00\x01\x00\x00", b"OTTO", b"true"), (
                    f"Invalid font header for {key}: {header!r}"
                )
                loaded = pygame.font.Font(path, 16)
                assert loaded is not None
        finally:
            pygame.font.quit()

    def test_app_version_reads_bundled_version_file(self, tmp_path, monkeypatch):
        (tmp_path / "VERSION").write_text("v2.3.4\n", encoding="utf-8")
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert get_app_version() == "2.3.4"

    def test_app_version_falls_back_to_default(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert get_app_version() == settings_module.DEFAULT_VERSION


class TestOsConfigDirectory:
    def test_linux_respects_absolute_xdg_config_home(self, tmp_path, monkeypatch):
        xdg = str(tmp_path / "xdg_cfg")
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
        assert get_config_dir() == os.path.join(xdg, APP_NAME)

    def test_linux_ignores_relative_xdg_config_home(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("XDG_CONFIG_HOME", "relative/path")
        monkeypatch.setenv("HOME", str(tmp_path))
        assert get_config_dir() == os.path.join(str(tmp_path), ".config", APP_NAME)

    def test_linux_default_config_dir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        assert get_config_dir() == os.path.join(str(tmp_path), ".config", APP_NAME)

    def test_windows_uses_appdata(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setenv("APPDATA", r"C:\Users\Player\AppData\Roaming")
        expected = os.path.join(r"C:\Users\Player\AppData\Roaming", APP_NAME)
        assert get_config_dir() == expected

    def test_windows_fallback_without_appdata(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.delenv("APPDATA", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        result = get_config_dir()
        assert result.endswith(os.path.join("AppData", "Roaming", APP_NAME))

    def test_macos_uses_application_support(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setenv("HOME", str(tmp_path))
        assert get_config_dir() == os.path.join(
            str(tmp_path), "Library", "Application Support", APP_NAME
        )

    def test_default_settings_file_outside_project_root(self):
        repo_saves = os.path.abspath(os.path.join(REPO_ROOT, "saves"))
        assert os.path.abspath(settings_module.CONFIG_DIR) != repo_saves
        assert os.path.abspath(settings_module.CONFIG_DIR) != REPO_ROOT


class TestSettingsPersistence:
    def test_save_and_load_roundtrip(self, tmp_path):
        cfg_file = tmp_path / "nested" / "botyarapong" / "settings.json"
        s = Settings(settings_file=str(cfg_file))
        assert not cfg_file.exists()
        assert s.resolution == tuple(DEFAULT_SETTINGS["resolution"])

        s.player_name = "Tester"
        s.resolution = (1920, 1080)
        s.fullscreen = False
        s.last_max_score = 11
        s.save()

        assert cfg_file.is_file()
        loaded = Settings(settings_file=str(cfg_file))
        assert loaded.player_name == "Tester"
        assert loaded.resolution == (1920, 1080)
        assert loaded.fullscreen is False
        assert loaded.last_max_score == 11

    def test_migrates_legacy_settings_once(self, tmp_path):
        legacy_file = tmp_path / "repo" / "saves" / "settings.json"
        legacy_file.parent.mkdir(parents=True)
        legacy_file.write_text(
            json.dumps({"player_name": "LegacyUser", "language": "ru"}),
            encoding="utf-8",
        )
        new_file = tmp_path / "os_config" / "botyarapong" / "settings.json"

        s = Settings(
            settings_file=str(new_file),
            legacy_settings_file=str(legacy_file),
        )
        assert s.player_name == "LegacyUser"
        assert s.get("language") == "ru"
        assert new_file.is_file()
        saved = json.loads(new_file.read_text(encoding="utf-8"))
        assert saved["player_name"] == "LegacyUser"

    def test_new_config_takes_precedence_over_legacy(self, tmp_path):
        legacy_file = tmp_path / "legacy.json"
        new_file = tmp_path / "new.json"
        legacy_file.write_text(json.dumps({"player_name": "Old"}), encoding="utf-8")
        new_file.write_text(json.dumps({"player_name": "New"}), encoding="utf-8")

        s = Settings(
            settings_file=str(new_file),
            legacy_settings_file=str(legacy_file),
        )
        assert s.player_name == "New"

    @pytest.mark.parametrize("bad_content", ["{not json", "[]", '"string"', "null"])
    def test_handles_corrupted_settings_gracefully(self, tmp_path, bad_content):
        cfg_file = tmp_path / "settings.json"
        cfg_file.write_text(bad_content, encoding="utf-8")
        s = Settings(settings_file=str(cfg_file))
        assert s.player_name == DEFAULT_SETTINGS["player_name"]


class TestPortabilityAndSelfCheck:
    def test_no_hardcoded_user_paths_or_missing_assets(self):
        forbidden = [
            re.compile(r"['\"]/home/[^'\"]+"),
            re.compile(r"['\"]/Users/[^'\"]+"),
            re.compile(r"['\"][A-Za-z]:\\+Users\\+"),
            re.compile(r"NotoColorEmoji\.ttf"),
        ]
        py_files = [
            os.path.join(REPO_ROOT, name)
            for name in sorted(os.listdir(REPO_ROOT))
            if name.endswith(".py")
        ]
        assert py_files
        for path in py_files:
            content = open(path, encoding="utf-8").read()
            for pattern in forbidden:
                match = pattern.search(content)
                assert match is None, (
                    f"Forbidden path/reference {match.group(0)!r} in {path}"
                )

    def test_cli_self_check_and_flags(self, capsys):
        assert app_main.main(["--version"]) == 0
        assert APP_NAME in capsys.readouterr().out

        assert app_main.main(["--config-dir"]) == 0
        assert settings_module.CONFIG_DIR in capsys.readouterr().out

        assert app_main.main(["--check"]) == 0
        assert "self-check OK" in capsys.readouterr().out
