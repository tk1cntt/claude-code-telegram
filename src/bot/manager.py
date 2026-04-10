"""BotManager — manages creation, lifecycle, and health tracking of N ClaudeCodeBot instances.

Replaces the single-bot create_application() pattern in main.py.
"""

from copy import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Dict, List, Literal, Optional

import structlog

from src.config.multi_bot import BotConfig, MultiBotConfig
from src.config.settings import Settings
from src.storage.facade import Storage

from .core import ClaudeCodeBot

logger = structlog.get_logger()

BotStatus = Literal["initializing", "running", "stopped", "error"]


@dataclass
class BotHealth:
    """Health tracking data for a single bot instance."""

    bot_id: str
    status: BotStatus
    last_heartbeat: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class BotManager:
    """Manages creation, lifecycle, and health tracking of N ClaudeCodeBot instances."""

    def __init__(
        self,
        multi_config: MultiBotConfig,
        global_settings: Settings,
        storage: Storage,
    ) -> None:
        """Initialize BotManager with config references.

        Args:
            multi_config: Multi-bot YAML configuration
            global_settings: Global Settings loaded from .env
            storage: Shared Storage instance (multi-tenant from Phase 9)
        """
        self.multi_config = multi_config
        self.global_settings = global_settings
        self.storage = storage
        self._bot_registry: Dict[str, BotHealth] = {}
        self._bot_instances: Dict[str, ClaudeCodeBot] = {}

    # --- Health tracking ---

    def _init_health(self, bot_id: str) -> None:
        """Create BotHealth entry with status 'initializing'."""
        self._bot_registry[bot_id] = BotHealth(
            bot_id=bot_id,
            status="initializing",
        )
        logger.info("Bot health initialized", bot_id=bot_id)

    def _update_health(
        self,
        bot_id: str,
        status: BotStatus,
        error_message: Optional[str] = None,
    ) -> None:
        """Update BotHealth status and heartbeat timestamp."""
        if bot_id not in self._bot_registry:
            self._init_health(bot_id)

        health = self._bot_registry[bot_id]
        health.status = status
        health.last_heartbeat = datetime.now(UTC)
        health.error_message = error_message

        logger.info(
            "Bot health updated",
            bot_id=bot_id,
            status=status,
            error_message=error_message,
        )

    @property
    def health_registry(self) -> Dict[str, BotHealth]:
        """Return a copy of the health registry."""
        return {k: copy(v) for k, v in self._bot_registry.items()}

    # --- Bot instance access ---

    def get_bot(self, bot_id: str) -> Optional[ClaudeCodeBot]:
        """Return ClaudeCodeBot instance or None."""
        return self._bot_instances.get(bot_id)

    def get_bot_ids(self) -> List[str]:
        """Return list of registered bot IDs."""
        return list(self._bot_instances.keys())

    @property
    def bot_count(self) -> int:
        """Return number of registered bot instances."""
        return len(self._bot_instances)

    @property
    def is_multi_bot(self) -> bool:
        """Return True if more than 1 bot is registered."""
        return self.bot_count > 1
