"""Test settings factory — create_bot_settings() and load_all_bot_configs()."""

import os
from pathlib import Path
import pytest
from pydantic import SecretStr, ValidationError

from src.config.loader import (
    create_bot_settings,
    is_multi_bot_mode,
    load_all_bot_configs,
    load_config,
)
from src.config.multi_bot import BotConfig, MultiBotConfig
from src.config.settings import Settings
from src.exceptions import ConfigurationError


def _make_bot_config(
    bot_id: str = "bot1",
    token: str = "123456:ABC-DEF_test-token",
    username: str = "test_bot_1",
    approved_directory: str | None = None,
    display_name: str | None = None,
) -> BotConfig:
    """Helper to create a BotConfig for tests."""
    return BotConfig(
        id=bot_id,
        token=token,
        username=username,
        approved_directory=approved_directory,
        display_name=display_name,
    )


def _make_global_settings(tmp_path: Path) -> "Settings":
    """Helper to create global Settings from env."""
    from src.config.settings import Settings

    return Settings(
        telegram_bot_token="123456:GLOBAL-TOKEN",
        telegram_bot_username="global_bot",
        approved_directory=str(tmp_path),
    )


# ---- create_bot_settings tests ----


def test_create_bot_settings_overrides_token_and_username(tmp_path: Path):
    """Token and username should be overridden from BotConfig."""
    global_settings = _make_global_settings(tmp_path)
    bot_config = _make_bot_config(token="999999:BOT-SPECIFIC", username="my_custom_bot")

    bot_settings = create_bot_settings(bot_config, global_settings)

    assert bot_settings.telegram_token_str == "999999:BOT-SPECIFIC"
    assert bot_settings.telegram_bot_username == "my_custom_bot"


def test_create_bot_settings_with_bot_specific_approved_directory(tmp_path: Path):
    """Bot-specific approved_directory should override global."""
    bot_dir = tmp_path / "bot_workspace"
    bot_dir.mkdir()

    global_settings = _make_global_settings(tmp_path)
    bot_config = _make_bot_config(approved_directory=str(bot_dir))

    bot_settings = create_bot_settings(bot_config, global_settings)

    assert bot_settings.approved_directory == bot_dir


def test_create_bot_settings_without_approved_directory_uses_global(tmp_path: Path):
    """When BotConfig has no approved_directory, use global."""
    global_settings = _make_global_settings(tmp_path)
    bot_config = _make_bot_config()  # no approved_directory

    bot_settings = create_bot_settings(bot_config, global_settings)

    assert bot_settings.approved_directory == global_settings.approved_directory


def test_create_bot_settings_preserves_global_settings(tmp_path: Path):
    """All global settings (feature flags, rate limits, MCP, etc.) should be preserved."""
    global_settings = _make_global_settings(tmp_path)
    # Set some non-default values
    global_settings_dict = {
        "telegram_bot_token": "123456:GLOBAL-TOKEN",
        "telegram_bot_username": "global_bot",
        "approved_directory": str(tmp_path),
        "enable_mcp": False,
        "enable_git_integration": False,
        "enable_file_uploads": False,
        "enable_quick_actions": False,
        "agentic_mode": False,
        "rate_limit_requests": 50,
        "rate_limit_window": 120,
        "rate_limit_burst": 10,
        "claude_max_turns": 100,
        "debug": True,
    }
    from src.config.settings import Settings

    global_settings = Settings(**global_settings_dict)

    bot_config = _make_bot_config()
    bot_settings = create_bot_settings(bot_config, global_settings)

    # Bot-specific fields overridden
    assert bot_settings.telegram_token_str == "123456:ABC-DEF_test-token"
    assert bot_settings.telegram_bot_username == "test_bot_1"

    # Global settings preserved
    assert bot_settings.enable_mcp is False
    assert bot_settings.enable_git_integration is False
    assert bot_settings.enable_file_uploads is False
    assert bot_settings.enable_quick_actions is False
    assert bot_settings.agentic_mode is False
    assert bot_settings.rate_limit_requests == 50
    assert bot_settings.rate_limit_window == 120
    assert bot_settings.rate_limit_burst == 10
    assert bot_settings.claude_max_turns == 100
    assert bot_settings.debug is True


def test_create_bot_settings_preserves_secretstr_fields(tmp_path: Path):
    """SecretStr fields (auth_token_secret, anthropic_api_key, etc.) should be preserved."""
    from src.config.settings import Settings

    global_settings = Settings(
        telegram_bot_token="123456:GLOBAL-TOKEN",
        telegram_bot_username="global_bot",
        approved_directory=str(tmp_path),
        auth_token_secret="my-secret",
        anthropic_api_key="sk-ant-test-key",
        mistral_api_key="mistral-test-key",
        openai_api_key="sk-openai-test-key",
    )

    bot_config = _make_bot_config()
    bot_settings = create_bot_settings(bot_config, global_settings)

    assert bot_settings.auth_token_secret is not None
    assert bot_settings.auth_token_secret.get_secret_value() == "my-secret"
    assert bot_settings.anthropic_api_key is not None
    assert bot_settings.anthropic_api_key.get_secret_value() == "sk-ant-test-key"
    assert bot_settings.mistral_api_key is not None
    assert bot_settings.mistral_api_key.get_secret_value() == "mistral-test-key"
    assert bot_settings.openai_api_key is not None
    assert bot_settings.openai_api_key.get_secret_value() == "sk-openai-test-key"


def test_create_bot_settings_none_secrets_not_set(tmp_path: Path):
    """When global has no secrets, bot settings should also have None."""
    # Explicitly pass None for all SecretStr fields to prevent env var pickup
    global_settings = Settings(
        telegram_bot_token="123456:GLOBAL-TOKEN",
        telegram_bot_username="global_bot",
        approved_directory=str(tmp_path),
        auth_token_secret=None,
        anthropic_api_key=None,
        mistral_api_key=None,
        openai_api_key=None,
    )
    bot_config = _make_bot_config()

    bot_settings = create_bot_settings(bot_config, global_settings)

    assert bot_settings.auth_token_secret is None
    assert bot_settings.anthropic_api_key is None
    assert bot_settings.mistral_api_key is None
    assert bot_settings.openai_api_key is None


def test_create_bot_settings_invalid_approved_directory_fails(tmp_path: Path):
    """Bot-specific approved_directory that doesn't exist should raise ValidationError."""
    global_settings = _make_global_settings(tmp_path)
    bot_config = _make_bot_config(approved_directory="/nonexistent/bot_dir")

    with pytest.raises(ValidationError):
        create_bot_settings(bot_config, global_settings)


# ---- load_all_bot_configs tests ----


def test_load_all_bot_configs_returns_correct_list(tmp_path: Path):
    """Should return global template + per-bot Settings for each bot in YAML."""
    bot1_dir = tmp_path / "bot1_workspace"
    bot1_dir.mkdir()
    bot2_dir = tmp_path / "bot2_workspace"
    bot2_dir.mkdir()

    yaml_content = (
        "bots:\n"
        "  - id: bot_alpha\n"
        "    token: '111111:ALPHA-TOKEN'\n"
        "    username: alpha_bot\n"
        f"    approved_directory: {bot1_dir}\n"
        "  - id: bot_beta\n"
        "    token: '222222:BETA-TOKEN'\n"
        "    username: beta_bot\n"
        f"    approved_directory: {bot2_dir}\n"
    )

    yaml_path = tmp_path / "multi_bot.yaml"
    yaml_path.write_text(yaml_content)

    # Set up env for global settings
    os.environ["TELEGRAM_BOT_TOKEN"] = "000000:GLOBAL-TOKEN"
    os.environ["TELEGRAM_BOT_USERNAME"] = "global_bot"
    os.environ["APPROVED_DIRECTORY"] = str(tmp_path)

    try:
        global_settings, bot_list = load_all_bot_configs(yaml_path, env="testing")

        assert len(bot_list) == 2

        # Bot 1
        assert bot_list[0].telegram_token_str == "111111:ALPHA-TOKEN"
        assert bot_list[0].telegram_bot_username == "alpha_bot"
        assert bot_list[0].approved_directory == bot1_dir

        # Bot 2
        assert bot_list[1].telegram_token_str == "222222:BETA-TOKEN"
        assert bot_list[1].telegram_bot_username == "beta_bot"
        assert bot_list[1].approved_directory == bot2_dir

        # Global template preserved
        assert global_settings.telegram_token_str == "000000:GLOBAL-TOKEN"
        assert global_settings.telegram_bot_username == "global_bot"
    finally:
        for key in [
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "APPROVED_DIRECTORY",
        ]:
            os.environ.pop(key, None)


def test_load_all_bot_configs_file_not_found(tmp_path: Path):
    """Should raise ConfigurationError when YAML file doesn't exist."""
    missing_path = tmp_path / "nonexistent.yaml"

    with pytest.raises(ConfigurationError) as exc_info:
        load_all_bot_configs(missing_path)

    assert "not found" in str(exc_info.value)


def test_load_all_bot_configs_bots_inherit_global_settings(tmp_path: Path):
    """Bots should inherit non-credential global settings (features, debug mode)."""
    os.environ["TELEGRAM_BOT_TOKEN"] = "000000:GLOBAL-TOKEN"
    os.environ["TELEGRAM_BOT_USERNAME"] = "global_bot"
    os.environ["APPROVED_DIRECTORY"] = str(tmp_path)
    os.environ["ENABLE_GIT_INTEGRATION"] = "false"

    yaml_content = (
        "bots:\n"
        "  - id: bot1\n"
        "    token: '111111:TOKEN'\n"
        "    username: bot_one\n"
    )
    yaml_path = tmp_path / "bots.yaml"
    yaml_path.write_text(yaml_content)

    try:
        global_settings, bot_list = load_all_bot_configs(yaml_path, env="testing")

        assert len(bot_list) == 1
        # Feature flag inherited from env var (not overridden by TestingConfig)
        assert bot_list[0].enable_git_integration is False
        # Token should be bot-specific, not global
        assert bot_list[0].telegram_token_str == "111111:TOKEN"
        # Debug/development from TestingConfig
        assert bot_list[0].debug is True
        assert bot_list[0].development_mode is True
        # Global template also has same non-credential settings
        assert global_settings.enable_git_integration is False
    finally:
        for key in [
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "APPROVED_DIRECTORY",
            "ENABLE_GIT_INTEGRATION",
        ]:
            os.environ.pop(key, None)


# ---- Backward compatibility tests ----


def test_no_multi_bot_config_load_config_returns_single_settings(tmp_path: Path):
    """Without MULTI_BOT_CONFIG, load_config should return single Settings unchanged."""
    # Ensure MULTI_BOT_CONFIG is not set
    os.environ.pop("MULTI_BOT_CONFIG", None)

    os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST-TOKEN"
    os.environ["TELEGRAM_BOT_USERNAME"] = "single_bot"
    os.environ["APPROVED_DIRECTORY"] = str(tmp_path)

    try:
        settings = load_config(env="testing")

        assert settings.telegram_token_str == "123456:TEST-TOKEN"
        assert settings.telegram_bot_username == "single_bot"
        # TestingConfig overrides approved_directory to /tmp/test_projects via setattr (string)
        assert str(settings.approved_directory) == "/tmp/test_projects"
    finally:
        for key in [
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "APPROVED_DIRECTORY",
        ]:
            os.environ.pop(key, None)


def test_is_multi_bot_mode_false_without_env(tmp_path: Path):
    """is_multi_bot_mode should return False when env var is not set."""
    from src.config.loader import is_multi_bot_mode

    os.environ.pop("MULTI_BOT_CONFIG", None)
    assert is_multi_bot_mode() is False


def test_is_multi_bot_mode_true_with_valid_file(tmp_path: Path):
    """is_multi_bot_mode should return True when env var points to valid file."""
    from src.config.loader import is_multi_bot_mode

    yaml_file = tmp_path / "bots.yaml"
    yaml_file.write_text("bots: []")
    os.environ["MULTI_BOT_CONFIG"] = str(yaml_file)

    try:
        assert is_multi_bot_mode() is True
    finally:
        os.environ.pop("MULTI_BOT_CONFIG", None)


def test_is_multi_bot_mode_false_with_missing_file():
    """is_multi_bot_mode should return False when file doesn't exist."""
    from src.config.loader import is_multi_bot_mode

    os.environ["MULTI_BOT_CONFIG"] = "/nonexistent/path/bots.yaml"

    try:
        assert is_multi_bot_mode() is False
    finally:
        os.environ.pop("MULTI_BOT_CONFIG", None)


def test_create_bot_settings_with_multi_bot_config_model(tmp_path: Path):
    """Integration: load MultiBotConfig from YAML and create settings from it."""
    yaml_content = (
        "bots:\n"
        "  - id: prod_bot\n"
        "    token: '100000:PROD-TOKEN'\n"
        "    username: production_bot\n"
        "    display_name: Production Bot\n"
        "  - id: dev_bot\n"
        "    token: '200000:DEV-TOKEN'\n"
        "    username: dev_bot\n"
        "    display_name: Dev Bot\n"
        f"    approved_directory: {tmp_path}/dev\n"
    )
    yaml_path = tmp_path / "multi.yaml"
    yaml_path.write_text(yaml_content)

    dev_dir = tmp_path / "dev"
    dev_dir.mkdir()

    from src.config.multi_bot import load_multi_bot_config

    multi_config = load_multi_bot_config(yaml_path)
    global_settings = _make_global_settings(tmp_path)

    assert len(multi_config.bots) == 2

    bot0_settings = create_bot_settings(multi_config.bots[0], global_settings)
    bot1_settings = create_bot_settings(multi_config.bots[1], global_settings)

    # Bot 0: uses global approved_directory
    assert bot0_settings.telegram_token_str == "100000:PROD-TOKEN"
    assert bot0_settings.telegram_bot_username == "production_bot"
    assert bot0_settings.approved_directory == tmp_path

    # Bot 1: uses own approved_directory
    assert bot1_settings.telegram_token_str == "200000:DEV-TOKEN"
    assert bot1_settings.telegram_bot_username == "dev_bot"
    assert bot1_settings.approved_directory == dev_dir
