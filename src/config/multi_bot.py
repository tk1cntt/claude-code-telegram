"""Multi-bot configuration from YAML.

Defines per-bot credentials (token, username) and optional settings
overrides. Loaded from a YAML file specified via MULTI_BOT_CONFIG env var.
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog
import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator

from src.exceptions import ConfigurationError

logger = structlog.get_logger()

# Telegram bot token pattern: digits:alphanumeric-dash-underscore
_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
# Bot ID: alphanumeric + underscore only
_BOT_ID_RE = re.compile(r"^[a-zA-Z0-9_]+$")


class BotConfig(BaseModel):
    """Per-bot credentials and optional overrides from YAML."""

    id: str = Field(..., description="Unique bot identifier")
    token: SecretStr = Field(..., description="Telegram bot token from BotFather")
    username: str = Field(..., description="Bot username without @")
    display_name: Optional[str] = Field(
        default=None, description="Human-friendly label"
    )
    approved_directory: Optional[str] = Field(
        default=None, description="Override global approved directory"
    )

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Bot ID cannot be empty")
        cleaned = v.strip()
        if not _BOT_ID_RE.match(cleaned):
            raise ValueError(
                f"Bot ID '{cleaned}' must be alphanumeric + underscore only"
            )
        return cleaned  # type: ignore[no-any-return]

    @field_validator("token")
    @classmethod
    def validate_token(cls, v: Any) -> SecretStr:
        if isinstance(v, SecretStr):
            token_str = v.get_secret_value()
        elif isinstance(v, str):
            token_str = v
        else:
            raise ValueError("Token must be a string")
        if not token_str:
            raise ValueError("Bot token cannot be empty")
        if not _TOKEN_RE.match(token_str):
            raise ValueError(
                f"Invalid Telegram bot token format. "
                f"Expected format: '123456:ABC-DEF...', got: '{token_str[:5]}...'"
            )
        return SecretStr(token_str)  # type: ignore[no-any-return]

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Bot username cannot be empty")
        # Strip leading @ if present
        cleaned = v.strip().lstrip("@")
        if not cleaned:
            raise ValueError("Bot username cannot be empty after stripping @")
        return cleaned  # type: ignore[no-any-return]

    def get_display_name(self) -> str:
        """Return human-friendly bot name."""
        return self.display_name or f"@{self.username}" or self.id

    def token_str(self) -> str:
        """Get token as plain string (use with caution — avoid logging)."""
        return self.token.get_secret_value()


class MultiBotConfig(BaseModel):
    """Top-level multi-bot configuration from YAML."""

    bots: List[BotConfig] = Field(..., min_length=1)
    defaults: Dict[str, Any] = Field(
        default_factory=dict,
        description="Global defaults applied to all bots",
    )

    @field_validator("bots")
    @classmethod
    def validate_unique_ids(cls, v: List[BotConfig]) -> List[BotConfig]:
        if not v:
            raise ValueError("At least one bot must be defined")
        seen_ids: set[str] = set()
        for bot in v:
            if bot.id in seen_ids:
                raise ValueError(
                    f"Duplicate bot ID: '{bot.id}'. Each bot must have a unique ID."
                )
            seen_ids.add(bot.id)
        return v  # type: ignore[no-any-return]


def get_bot_display_name(bot: BotConfig) -> str:
    """Return human-friendly bot name for logging/UI.

    Useful for /list_bots command and structured logging output.
    """
    return bot.display_name or bot.username or bot.id


def load_multi_bot_config(path: Path) -> MultiBotConfig:
    """Load and validate multi-bot configuration from a YAML file.

    Args:
        path: Path to the YAML configuration file

    Returns:
        Validated MultiBotConfig instance

    Raises:
        ConfigurationError: If file not found, invalid YAML, or validation fails
    """
    if not path.exists():
        raise ConfigurationError(
            f"Multi-bot config file not found: {path}"
        )

    try:
        with open(path, encoding="utf-8") as f:
            raw_data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ConfigurationError(
            f"Invalid YAML in multi-bot config ({path}): {e}"
        ) from e

    if not isinstance(raw_data, dict):
        raise ConfigurationError(
            f"Multi-bot config must be a YAML mapping, got {type(raw_data).__name__}"
        )

    try:
        config = MultiBotConfig(**raw_data)
    except Exception as e:
        raise ConfigurationError(
            f"Invalid multi-bot config: {e}"
        ) from e

    logger.info(
        "Multi-bot config loaded",
        path=str(path),
        bot_count=len(config.bots),
        bot_ids=[b.id for b in config.bots],
        has_defaults=bool(config.defaults),
    )

    return config
