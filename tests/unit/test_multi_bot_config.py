"""Tests for multi-bot configuration loading."""

from pathlib import Path

import pytest
from pydantic import SecretStr

from src.config.multi_bot import (
    BotConfig,
    MultiBotConfig,
    load_multi_bot_config,
)
from src.exceptions import ConfigurationError


class TestBotConfig:
    """Test BotConfig validation."""

    def test_valid_bot_config(self):
        bot = BotConfig(
            id="bot_1",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="my_test_bot",
        )
        assert bot.id == "bot_1"
        assert bot.token.get_secret_value() == "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
        assert bot.username == "my_test_bot"
        assert bot.display_name is None
        assert bot.approved_directory is None

    def test_valid_bot_config_with_overrides(self):
        bot = BotConfig(
            id="bot_2",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="my_bot",
            display_name="My Bot",
            approved_directory="/path/to/bot2",
        )
        assert bot.display_name == "My Bot"
        assert bot.approved_directory == "/path/to/bot2"

    def test_username_strips_at_symbol(self):
        bot = BotConfig(
            id="bot_1",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="@my_bot",
        )
        assert bot.username == "my_bot"

    def test_empty_id_rejected(self):
        with pytest.raises(ValueError, match="cannot be empty"):
            BotConfig(
                id="",
                token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
                username="my_bot",
            )

    def test_invalid_id_characters_rejected(self):
        with pytest.raises(ValueError, match="alphanumeric \\+ underscore"):
            BotConfig(
                id="bot-1",
                token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
                username="my_bot",
            )

    def test_empty_token_rejected(self):
        with pytest.raises(ValueError, match="cannot be empty"):
            BotConfig(
                id="bot_1",
                token="",
                username="my_bot",
            )

    def test_invalid_token_format_rejected(self):
        with pytest.raises(ValueError, match="Invalid Telegram bot token format"):
            BotConfig(
                id="bot_1",
                token="not-a-valid-token",
                username="my_bot",
            )

    def test_empty_username_rejected(self):
        with pytest.raises(ValueError, match="cannot be empty"):
            BotConfig(
                id="bot_1",
                token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
                username="",
            )

    def test_get_display_name_uses_username(self):
        bot = BotConfig(
            id="bot_1",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="my_bot",
        )
        assert bot.get_display_name() == "@my_bot"

    def test_get_display_name_uses_display_name_if_set(self):
        bot = BotConfig(
            id="bot_1",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="my_bot",
            display_name="My Bot",
        )
        assert bot.get_display_name() == "My Bot"

    def test_token_str_returns_plain_string(self):
        bot = BotConfig(
            id="bot_1",
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            username="my_bot",
        )
        assert bot.token_str() == "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
        assert isinstance(bot.token_str(), str)


class TestMultiBotConfig:
    """Test MultiBotConfig validation."""

    def test_valid_multi_bot_config(self):
        bots = [
            BotConfig(
                id="bot_1",
                token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
                username="bot_one",
            ),
            BotConfig(
                id="bot_2",
                token="789012:XYZ-ABC4567jkLmn-opq89R3w2v345tx22",
                username="bot_two",
            ),
        ]
        config = MultiBotConfig(bots=bots, defaults={"verbose_level": 2})
        assert len(config.bots) == 2
        assert config.defaults == {"verbose_level": 2}

    def test_empty_bots_list_rejected(self):
        with pytest.raises(Exception):  # pydantic ValidationError
            MultiBotConfig(bots=[])

    def test_duplicate_ids_rejected(self):
        bots = [
            BotConfig(
                id="bot_1",
                token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
                username="bot_one",
            ),
            BotConfig(
                id="bot_1",
                token="789012:XYZ-ABC4567jkLmn-opq89R3w2v345tx22",
                username="bot_two",
            ),
        ]
        with pytest.raises(ValueError, match="Duplicate bot ID"):
            MultiBotConfig(bots=bots)


class TestLoadMultiBotConfig:
    """Test YAML file loading."""

    def test_load_valid_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "bots.yaml"
        yaml_file.write_text(
            """
defaults:
  verbose_level: 1

bots:
  - id: bot_1
    token: "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
    username: "bot_one"
  - id: bot_2
    token: "789012:XYZ-ABC4567jkLmn-opq89R3w2v345tx22"
    username: "bot_two"
    display_name: "Bot Two"
""",
            encoding="utf-8",
        )

        config = load_multi_bot_config(yaml_file)
        assert len(config.bots) == 2
        assert config.defaults == {"verbose_level": 1}
        assert config.bots[0].id == "bot_1"
        assert config.bots[1].display_name == "Bot Two"

    def test_file_not_found(self, tmp_path: Path):
        missing = tmp_path / "nonexistent.yaml"
        with pytest.raises(ConfigurationError, match="not found"):
            load_multi_bot_config(missing)

    def test_invalid_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "bad.yaml"
        yaml_file.write_text(":::invalid: yaml: {{[", encoding="utf-8")

        with pytest.raises(ConfigurationError, match="Invalid YAML"):
            load_multi_bot_config(yaml_file)

    def test_missing_token_in_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "missing_token.yaml"
        yaml_file.write_text(
            """
bots:
  - id: bot_1
    username: "my_bot"
""",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError, match="Invalid multi-bot config"):
            load_multi_bot_config(yaml_file)

    def test_missing_username_in_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "missing_username.yaml"
        yaml_file.write_text(
            """
bots:
  - id: bot_1
    token: "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
""",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError, match="Invalid multi-bot config"):
            load_multi_bot_config(yaml_file)

    def test_duplicate_ids_in_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "duplicates.yaml"
        yaml_file.write_text(
            """
bots:
  - id: bot_1
    token: "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
    username: "bot_one"
  - id: bot_1
    token: "789012:XYZ-ABC4567jkLmn-opq89R3w2v345tx22"
    username: "bot_two"
""",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError, match="Duplicate bot ID"):
            load_multi_bot_config(yaml_file)

    def test_empty_bots_in_yaml(self, tmp_path: Path):
        yaml_file = tmp_path / "empty.yaml"
        yaml_file.write_text("bots: []\n", encoding="utf-8")

        with pytest.raises(ConfigurationError, match="Invalid multi-bot config"):
            load_multi_bot_config(yaml_file)

    def test_yaml_with_defaults(self, tmp_path: Path):
        yaml_file = tmp_path / "with_defaults.yaml"
        yaml_file.write_text(
            """
defaults:
  verbose_level: 2
  enable_mcp: true
  rate_limit_rpm: 60

bots:
  - id: bot_1
    token: "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
    username: "my_bot"
""",
            encoding="utf-8",
        )

        config = load_multi_bot_config(yaml_file)
        assert config.defaults["verbose_level"] == 2
        assert config.defaults["enable_mcp"] is True
        assert config.defaults["rate_limit_rpm"] == 60
        assert len(config.bots) == 1

    def test_not_yaml_format(self, tmp_path: Path):
        yaml_file = tmp_path / "not_yaml.yaml"
        yaml_file.write_text("just plain text, not yaml mapping", encoding="utf-8")

        with pytest.raises(ConfigurationError, match="must be a YAML mapping"):
            load_multi_bot_config(yaml_file)
