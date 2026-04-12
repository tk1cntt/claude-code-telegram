"""Configuration loading with environment detection."""

import os
from pathlib import Path
from typing import Any, Optional

import structlog
from dotenv import load_dotenv
from pydantic import SecretStr

from src.exceptions import ConfigurationError, InvalidConfigError

from .environments import DevelopmentConfig, ProductionConfig, TestingConfig
from .multi_bot import BotConfig, load_multi_bot_config
from .settings import Settings

logger = structlog.get_logger()


def is_multi_bot_mode() -> bool:
    """Check if MULTI_BOT_CONFIG env var is set and points to valid file."""
    path = os.getenv("MULTI_BOT_CONFIG")
    if not path:
        return False
    return Path(path).exists()


def _load_first_bot_for_compat(
    multi_path: Path,
    env: Optional[str],
    config_file: Optional[Path],
) -> Settings:
    """Load multi-bot config and return first bot's settings for backward compat.

    Allows existing code that calls load_config() (expecting single Settings)
    to work unchanged in multi-bot mode.
    """
    multi_path = Path(multi_path)
    if not multi_path.exists():
        raise ConfigurationError(
            f"MULTI_BOT_CONFIG points to non-existent file: {multi_path}"
        )

    _, bot_settings_list = load_all_bot_configs(multi_path, env, config_file)

    if not bot_settings_list:
        raise ConfigurationError("Multi-bot config has no bots defined")

    logger.info(
        "Multi-bot mode: returning first bot for compat",
        bot_id=bot_settings_list[0].telegram_bot_username,
        total_bots=len(bot_settings_list),
    )

    return bot_settings_list[0]


def load_config(
    env: Optional[str] = None, config_file: Optional[Path] = None
) -> Settings:
    """Load configuration based on environment.

    In multi-bot mode (MULTI_BOT_CONFIG env var set), returns the first bot's
    settings for backward compatibility with existing single-call code.

    Args:
        env: Environment name (development, testing, production)
        config_file: Optional path to configuration file

    Returns:
        Configured Settings instance

    Raises:
        ConfigurationError: If configuration is invalid
    """
    # Check for multi-bot mode — return first bot for backward compat
    multi_bot_path_str = os.getenv("MULTI_BOT_CONFIG")
    if multi_bot_path_str:
        return _load_first_bot_for_compat(
            Path(multi_bot_path_str), env, config_file
        )

    # Load .env file explicitly
    env_file = config_file or Path(".env")
    if env_file.exists():
        logger.info("Loading .env file", path=str(env_file))
        load_dotenv(env_file)
    else:
        logger.warning("No .env file found", path=str(env_file))

    # Determine environment
    env = env or os.getenv("ENVIRONMENT", "development")
    logger.info("Loading configuration", environment=env)

    try:
        # Debug: Log key environment variables before Settings creation
        logger.debug(
            "Environment variables check",
            telegram_bot_token_set=bool(os.getenv("TELEGRAM_BOT_TOKEN")),
            telegram_bot_username=os.getenv("TELEGRAM_BOT_USERNAME"),
            approved_directory=os.getenv("APPROVED_DIRECTORY"),
            debug_mode=os.getenv("DEBUG"),
        )

        # Load base settings from environment variables
        # pydantic-settings will automatically read from environment variables
        settings = Settings()  # type: ignore[call-arg]

        # Apply environment-specific overrides
        settings = _apply_environment_overrides(settings, env)

        # Validate configuration
        _validate_config(settings)

        logger.info(
            "Configuration loaded successfully",
            environment=env,
            debug=settings.debug,
            approved_directory=str(settings.approved_directory),
            features_enabled=_get_enabled_features_summary(settings),
        )

        return settings

    except Exception as e:
        logger.error("Failed to load configuration", error=str(e), environment=env)
        raise ConfigurationError(f"Configuration loading failed: {e}") from e


def _apply_environment_overrides(settings: Settings, env: Optional[str]) -> Settings:
    """Apply environment-specific configuration overrides."""
    overrides = {}

    if env == "development":
        overrides = DevelopmentConfig.as_dict()
    elif env == "testing":
        overrides = TestingConfig.as_dict()
    elif env == "production":
        overrides = ProductionConfig.as_dict()
    else:
        logger.warning("Unknown environment, using default settings", environment=env)

    # Apply overrides
    for key, value in overrides.items():
        if hasattr(settings, key):
            setattr(settings, key, value)
            logger.debug(
                "Applied environment override", key=key, value=value, environment=env
            )

    return settings


def _validate_config(settings: Settings) -> None:
    """Perform additional runtime validation."""
    # Check file system permissions
    try:
        if not os.access(settings.approved_directory, os.R_OK | os.X_OK):
            raise InvalidConfigError(
                f"Cannot access approved directory: {settings.approved_directory}"
            )
    except OSError as e:
        raise InvalidConfigError(f"Error accessing approved directory: {e}") from e

    # Validate feature dependencies
    if settings.enable_mcp and not settings.mcp_config_path:
        raise InvalidConfigError("MCP enabled but no config path provided")

    if settings.enable_token_auth and not settings.auth_token_secret:
        raise InvalidConfigError("Token auth enabled but no secret provided")

    if settings.enable_project_threads:
        if (
            settings.project_threads_mode == "group"
            and settings.project_threads_chat_id is None
        ):
            raise InvalidConfigError(
                "Project thread mode is 'group' but no project_threads_chat_id provided"
            )
        if not settings.projects_config_path:
            raise InvalidConfigError(
                "Project thread mode enabled but no projects_config_path provided"
            )
        if not settings.projects_config_path.exists():
            raise InvalidConfigError(
                f"Projects config not found: {settings.projects_config_path}"
            )

    # Validate database path for SQLite
    if settings.database_url.startswith("sqlite:///"):
        db_path = settings.database_path
        if db_path:
            # Ensure parent directory exists
            db_path.parent.mkdir(parents=True, exist_ok=True)

    # Validate rate limiting settings
    # (0 means unlimited — skip validation when budget is disabled)
    if settings.rate_limit_requests < 0:
        raise InvalidConfigError("rate_limit_requests must be non-negative")

    if settings.rate_limit_window <= 0:
        raise InvalidConfigError("rate_limit_window must be positive")

    if settings.claude_timeout_seconds <= 0:
        raise InvalidConfigError("claude_timeout_seconds must be positive")

    # Validate cost limits (0 = unlimited, only error on negative)
    if settings.claude_max_cost_per_user < 0:
        raise InvalidConfigError("claude_max_cost_per_user must be non-negative")

    if settings.claude_max_cost_per_request < 0:
        raise InvalidConfigError("claude_max_cost_per_request must be non-negative")


def _get_enabled_features_summary(settings: Settings) -> list[str]:
    """Get a summary of enabled features for logging."""
    features = []
    if settings.enable_mcp:
        features.append("mcp")
    if settings.enable_git_integration:
        features.append("git")
    if settings.enable_file_uploads:
        features.append("file_uploads")
    if settings.enable_quick_actions:
        features.append("quick_actions")
    if settings.enable_token_auth:
        features.append("token_auth")
    if settings.webhook_url:
        features.append("webhook")
    return features


def create_bot_settings(
    bot_config: BotConfig,
    global_settings: Settings,
) -> Settings:
    """Create a per-bot Settings instance from global defaults + bot overrides.

    Args:
        bot_config: Per-bot credentials from YAML (token, username, optional overrides)
        global_settings: Global Settings loaded from .env

    Returns:
        Settings instance configured for this specific bot
    """
    # Start with global settings dict (SecretStr preserved as-is via model_dump)
    values: dict[str, Any] = global_settings.model_dump()

    # Preserve None SecretStr fields — model_dump converts None → SecretStr('')
    # and pydantic coerces empty SecretStr back to empty on re-creation
    for key in [
        "auth_token_secret",
        "anthropic_api_key",
        "mistral_api_key",
        "openai_api_key",
    ]:
        original = getattr(global_settings, key, None)
        if original is None or (isinstance(original, SecretStr) and original.get_secret_value() == ""):
            values[key] = None

    # Override bot-specific fields (always set from YAML)
    # SecretStr needs explicit re-wrapping since model_dump() unwraps it
    values["telegram_bot_token"] = bot_config.token
    values["telegram_bot_username"] = bot_config.username

    # Override approved_directory if bot has its own
    if bot_config.approved_directory is not None:
        values["approved_directory"] = bot_config.approved_directory

    # Use model_validate to construct Settings from our values dict
    # without pydantic-settings reading from env vars/.env file
    return Settings.model_validate(values)


def _load_global_settings_for_multi_bot(
    env: Optional[str], config_file: Optional[Path],
) -> Settings:
    """Load global settings for multi-bot mode without bot-specific .env fields.

    Manually loads .env while skipping TELEGRAM_BOT_TOKEN and
    TELEGRAM_BOT_USERNAME so these required fields fall back to safe
    dummy defaults. Per-bot tokens come exclusively from the YAML config.

    This ensures multi-bot tokens come exclusively from the YAML config,
    not from the .env file.
    """
    from pydantic import SecretStr

    # Save and remove bot-specific env vars so pydantic-settings won't pick them up
    saved_token = os.environ.pop("TELEGRAM_BOT_TOKEN", None)
    saved_username = os.environ.pop("TELEGRAM_BOT_USERNAME", None)
    try:
        # Manually load .env but skip bot-specific lines
        env_file = config_file or Path(".env")
        if env_file.exists():
            from dotenv import dotenv_values
            dotenv_vars = dotenv_values(env_file)
            for key, value in dotenv_vars.items():
                key_upper = key.upper()
                if key_upper not in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_USERNAME"):
                    if value is not None and key_upper not in os.environ:
                        os.environ[key_upper] = value

        # Build values dict with dummy bot-specific fields
        # These will be overridden by create_bot_settings() per-bot anyway
        values: dict[str, Any] = {
            "telegram_bot_token": SecretStr("multi-bot-placeholder:00000"),
            "telegram_bot_username": "multi_bot",
            "approved_directory": Path(os.environ.get("APPROVED_DIRECTORY", ".")),
        }
        settings = Settings(**values)  # type: ignore[arg-type]
        settings = _apply_environment_overrides(settings, env)
        _validate_config(settings)
        return settings
    finally:
        # Restore bot-specific env vars
        if saved_token is not None:
            os.environ["TELEGRAM_BOT_TOKEN"] = saved_token
        if saved_username is not None:
            os.environ["TELEGRAM_BOT_USERNAME"] = saved_username


def load_all_bot_configs(
    multi_config_path: Path,
    env: Optional[str] = None,
    config_file: Optional[Path] = None,
) -> tuple[Settings, list[Settings]]:
    """Load global settings + per-bot settings from YAML.

    Args:
        multi_config_path: Path to multi-bot YAML config
        env: Environment name (development, testing, production)
        config_file: Optional path to .env file

    Returns:
        Tuple of (global_settings_template, list_of_per_bot_settings)

    Raises:
        ConfigurationError: If YAML file not found or invalid
    """
    # Load global settings without bot-specific .env fields (token/username
    # come exclusively from the YAML config, not from .env)
    global_settings = _load_global_settings_for_multi_bot(env, config_file)

    # Load multi-bot YAML
    multi_config = load_multi_bot_config(multi_config_path)

    # Create per-bot settings
    bot_settings_list = [
        create_bot_settings(bc, global_settings) for bc in multi_config.bots
    ]

    return global_settings, bot_settings_list


def create_test_config(**overrides: Any) -> Settings:
    """Create configuration for testing with optional overrides.

    Args:
        **overrides: Configuration values to override

    Returns:
        Settings instance configured for testing
    """
    # Start with testing defaults
    test_values = TestingConfig.as_dict()

    # Add required fields for testing
    test_values.update(
        {
            "telegram_bot_token": "test_token_123",
            "telegram_bot_username": "test_bot",
            "approved_directory": "/tmp/test_projects",
        }
    )

    # Apply any overrides
    test_values.update(overrides)

    # Ensure test directory exists
    test_dir = Path(test_values["approved_directory"])
    test_dir.mkdir(parents=True, exist_ok=True)

    # Create settings with test values
    settings = Settings(**test_values)

    return settings
