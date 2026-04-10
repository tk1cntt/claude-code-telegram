"""Tests for backward compatibility between single-bot and multi-bot modes."""

import os
from pathlib import Path
from unittest import mock

import pytest

from src.config.loader import is_multi_bot_mode, load_config
from src.config.multi_bot import load_multi_bot_config
from src.exceptions import ConfigurationError


class TestIsMultiBotMode:
    """Test the is_multi_bot_mode() helper."""

    def test_no_env_var_returns_false(self):
        """When MULTI_BOT_CONFIG is not set, returns False."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MULTI_BOT_CONFIG", None)
            assert is_multi_bot_mode() is False

    def test_env_var_set_file_missing_returns_false(self, tmp_path: Path):
        """When env var is set but file doesn't exist, returns False."""
        missing_file = str(tmp_path / "nonexistent.yaml")
        with mock.patch.dict(os.environ, {"MULTI_BOT_CONFIG": missing_file}):
            assert is_multi_bot_mode() is False

    def test_env_var_set_file_exists_returns_true(self, tmp_path: Path):
        """When env var is set and file exists, returns True."""
        yaml_file = tmp_path / "bots.yaml"
        yaml_file.write_text("bots:\n  - id: bot_1\n    token: 123:abc\n    username: x\n")
        with mock.patch.dict(os.environ, {"MULTI_BOT_CONFIG": str(yaml_file)}):
            assert is_multi_bot_mode() is True


class TestLoadConfigSingleBot:
    """Test that single-bot mode (env vars) still works without regression."""

    def test_load_config_without_multi_bot_config(self, tmp_path: Path):
        """load_config works normally when MULTI_BOT_CONFIG is not set."""
        env_file = tmp_path / ".env"
        projects_dir = tmp_path / "projects"
        projects_dir.mkdir()

        env_file.write_text(
            f"TELEGRAM_BOT_TOKEN=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11\n"
            f"TELEGRAM_BOT_USERNAME=test_bot\n"
            f"APPROVED_DIRECTORY={projects_dir}\n"
            f"ENVIRONMENT=testing\n",
            encoding="utf-8",
        )

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MULTI_BOT_CONFIG", None)
            settings = load_config(env="testing", config_file=env_file)

        assert settings.telegram_bot_username == "test_bot"
        # TestingConfig overrides approved_directory to /tmp/test_projects via setattr (string)
        assert str(settings.approved_directory) == "/tmp/test_projects"

    def test_load_config_with_invalid_multi_bot_config_path(self, tmp_path: Path):
        """load_config raises ConfigurationError for invalid MULTI_BOT_CONFIG path.

        Fail-fast: if MULTI_BOT_CONFIG is set but the file is missing,
        we crash at startup with a clear error rather than silently
        falling back to single-bot mode (D-08).
        """
        env_file = tmp_path / ".env"
        projects_dir = tmp_path / "projects"
        projects_dir.mkdir()
        env_file.write_text(
            f"TELEGRAM_BOT_TOKEN=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11\n"
            f"TELEGRAM_BOT_USERNAME=test_bot\n"
            f"APPROVED_DIRECTORY={projects_dir}\n"
            f"ENVIRONMENT=testing\n",
            encoding="utf-8",
        )
        missing_config = str(tmp_path / "nonexistent_bots.yaml")

        with mock.patch.dict(os.environ, {"MULTI_BOT_CONFIG": missing_config}):
            with pytest.raises(ConfigurationError, match="non-existent file"):
                load_config(env="testing", config_file=env_file)


class TestLoadMultiBotConfigErrors:
    """Test load_multi_bot_config error handling."""

    def test_file_not_found_raises_configuration_error(self, tmp_path: Path):
        """Missing YAML file raises ConfigurationError."""
        missing = tmp_path / "nonexistent.yaml"
        with pytest.raises(ConfigurationError, match="not found"):
            load_multi_bot_config(missing)

    def test_invalid_path_raises_configuration_error(self):
        """Invalid MULTI_BOT_CONFIG path raises ConfigurationError when loaded."""
        with pytest.raises(ConfigurationError, match="not found"):
            load_multi_bot_config(Path("/nonexistent/path/bots.yaml"))
