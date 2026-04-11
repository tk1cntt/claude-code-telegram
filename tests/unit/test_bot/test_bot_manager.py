"""BotManager unit tests.

Tests the BotManager class for health tracking, bot instance creation,
lifecycle management, and multi-bot detection.
"""

from copy import copy
from datetime import UTC, datetime
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bot.manager import BotHealth, BotManager


def _make_mock_storage() -> MagicMock:
    """Create a mock Storage with a mock db_manager."""
    storage = MagicMock()
    storage.db_manager = MagicMock()
    return storage


def _make_multi_config(num_bots: int = 1) -> MagicMock:
    """Create a mock MultiBotConfig with the given number of bots."""
    bots = []
    for i in range(num_bots):
        bot_config = MagicMock()
        bot_config.id = f"bot_{i + 1}"
        bots.append(bot_config)

    multi_config = MagicMock()
    multi_config.bots = bots
    return multi_config


def _make_bot_manager(
    num_bots: int = 1,
    storage: Any = None,
    global_settings: Any = None,
) -> BotManager:
    """Create a BotManager with mocked dependencies."""
    multi_config = _make_multi_config(num_bots)
    if storage is None:
        storage = _make_mock_storage()
    if global_settings is None:
        global_settings = MagicMock()
        global_settings.database_url = "sqlite:///:memory:"
        global_settings.anthropic_api_key_str = "sk-test"
        global_settings.anthropic_api_key = "sk-test"

    manager = BotManager(
        multi_config=multi_config,
        global_settings=global_settings,
        storage=storage,
    )

    # Pre-populate _bot_instances and _bot_registry so is_multi_bot/bot_count work
    for i in range(num_bots):
        bot_id = f"bot_{i + 1}"
        manager._bot_instances[bot_id] = MagicMock()
        manager._bot_registry[bot_id] = BotHealth(bot_id=bot_id, status="running")

    return manager


class TestBotHealth:
    """Test BotHealth dataclass behavior."""

    def test_bot_health_created_with_initializing_status(self) -> None:
        health = BotHealth(bot_id="bot_a", status="initializing")
        assert health.bot_id == "bot_a"
        assert health.status == "initializing"
        assert health.last_heartbeat is None
        assert health.error_message is None

    def test_bot_health_updated(self) -> None:
        health = BotHealth(bot_id="bot_a", status="initializing")
        health.status = "running"
        health.last_heartbeat = datetime.now(UTC)
        assert health.status == "running"
        assert health.last_heartbeat is not None

    def test_bot_health_error(self) -> None:
        health = BotHealth(
            bot_id="bot_a",
            status="error",
            error_message="Connection refused",
        )
        assert health.status == "error"
        assert health.error_message == "Connection refused"

    def test_bot_health_copy_is_independent(self) -> None:
        health = BotHealth(bot_id="bot_a", status="running")
        health_copy = copy(health)
        health_copy.status = "stopped"
        assert health.status == "running"
        assert health_copy.status == "stopped"


class TestBotHealthRegistry:
    """Test BotManager health tracking methods."""

    def test_init_health_creates_entry(self) -> None:
        manager = _make_bot_manager()
        manager._init_health("bot_a")
        assert "bot_a" in manager._bot_registry
        assert manager._bot_registry["bot_a"].status == "initializing"

    def test_update_health_updates_existing(self) -> None:
        manager = _make_bot_manager()
        manager._init_health("bot_a")
        manager._update_health("bot_a", "running")
        health = manager._bot_registry["bot_a"]
        assert health.status == "running"
        assert health.last_heartbeat is not None

    def test_update_health_creates_if_missing(self) -> None:
        manager = _make_bot_manager()
        manager._update_health("bot_b", "running")
        assert "bot_b" in manager._bot_registry
        assert manager._bot_registry["bot_b"].status == "running"

    def test_update_health_sets_error_message(self) -> None:
        manager = _make_bot_manager()
        manager._update_health("bot_a", "error", "Timeout")
        health = manager._bot_registry["bot_a"]
        assert health.status == "error"
        assert health.error_message == "Timeout"

    def test_health_registry_returns_copy(self) -> None:
        manager = _make_bot_manager()
        manager._init_health("bot_a")
        registry = manager.health_registry
        registry["bot_a"].status = "hacked"
        assert manager._bot_registry["bot_a"].status == "initializing"

    def test_get_bot_returns_none_for_nonexistent(self) -> None:
        manager = _make_bot_manager()
        assert manager.get_bot("nonexistent") is None


class TestBotInstanceCreation:
    """Test BotManager._create_bot_instance with mocked dependencies."""

    def _create_bot_manager_with_mocks(self) -> tuple[BotManager, MagicMock, MagicMock]:
        """Create BotManager with all dependencies mocked for instance creation."""
        storage = _make_mock_storage()
        manager = _make_bot_manager(num_bots=1, storage=storage)

        # Clear pre-populated instances (helper adds them for is_multi_bot tests)
        manager._bot_instances.clear()
        manager._bot_registry.clear()

        # Mock shared dependencies
        shared_bus = MagicMock()
        shared_validator = MagicMock()

        # Mock BotConfig
        bot_config = MagicMock()
        bot_config.id = "test_bot"
        bot_config.token = MagicMock()
        bot_config.token.get_secret_value.return_value = "123456:ABC-DEF"
        bot_config.username = "test_bot"
        bot_config.approved_directory = None

        # Mock Settings
        settings = MagicMock()
        settings.allowed_users = [123]
        settings.enable_token_auth = False
        settings.development_mode = False
        settings.database_url = "sqlite:///:memory:"
        settings.approved_directory = "/tmp/test"
        settings.rate_limit_requests = 10
        settings.rate_limit_window = 60
        settings.rate_limit_burst = 20
        settings.claude_max_cost_per_user = 5.0
        settings.anthropic_api_key = "sk-test"
        settings.anthropic_api_key_str = "sk-test"

        return manager, bot_config, settings, shared_bus, shared_validator

    def test_create_bot_instance_returns_bot(self) -> None:
        """_create_bot_instance creates a ClaudeCodeBot instance."""
        manager, bot_config, settings, shared_bus, shared_validator = \
            self._create_bot_manager_with_mocks()

        with patch("src.bot.manager.ClaudeCodeBot") as MockClaudeBot:
            mock_bot = MagicMock()
            MockClaudeBot.return_value = mock_bot

            bot = manager._create_bot_instance(
                bot_config=bot_config,
                settings=settings,
                storage=manager.storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

            assert bot is mock_bot
            MockClaudeBot.assert_called_once()

    def test_create_bot_instance_stores_in_registry(self) -> None:
        """Created bot is stored in _bot_instances."""
        manager, bot_config, settings, shared_bus, shared_validator = \
            self._create_bot_manager_with_mocks()

        with patch("src.bot.manager.ClaudeCodeBot") as MockClaudeBot:
            MockClaudeBot.return_value = MagicMock()
            manager._create_bot_instance(
                bot_config=bot_config,
                settings=settings,
                storage=manager.storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

            assert "test_bot" in manager._bot_instances
            assert manager.bot_count == 1

    def test_create_bot_instance_health_updated_to_stopped(self) -> None:
        """After creation, health is updated to 'stopped'."""
        manager, bot_config, settings, shared_bus, shared_validator = \
            self._create_bot_manager_with_mocks()

        with patch("src.bot.manager.ClaudeCodeBot", return_value=MagicMock()):
            manager._create_bot_instance(
                bot_config=bot_config,
                settings=settings,
                storage=manager.storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

            health = manager._bot_registry.get("test_bot")
            assert health is not None
            assert health.status == "stopped"


class TestBotLifecycle:
    """Test BotManager lifecycle methods."""

    async def test_start_bot_nonexistent_raises(self) -> None:
        """Starting a nonexistent bot raises ValueError via _start_with_retry."""
        manager = _make_bot_manager()
        manager.multi_config.bots = []

        # Create a fake bot config for the nonexistent bot
        fake_config = MagicMock()
        fake_config.id = "nonexistent"

        result = await manager._start_with_retry(
            fake_config, MagicMock(), MagicMock()
        )
        assert result is False

    async def test_stop_bot_nonexistent_is_noop(self) -> None:
        """Stopping a nonexistent bot is a no-op."""
        manager = _make_bot_manager()
        # _shutdown_single_bot should not raise for nonexistent bots
        await manager._shutdown_single_bot("nonexistent")

    async def test_stop_all_bots_empty_is_noop(self) -> None:
        """stop_all_bots with no bots is a no-op."""
        manager = _make_bot_manager()
        # Clear pre-populated instances from helper
        manager._bot_instances.clear()
        await manager.stop_all_bots()  # Should not raise

    def test_is_multi_bot_single(self) -> None:
        """is_multi_bot returns False for 1 bot."""
        manager = _make_bot_manager(num_bots=1)
        assert manager.is_multi_bot is False

    def test_is_multi_bot_multiple(self) -> None:
        """is_multi_bot returns True for 2+ bots."""
        manager = _make_bot_manager(num_bots=2)
        assert manager.is_multi_bot is True

    def test_get_bot_ids_returns_empty_when_no_bots(self) -> None:
        manager = _make_bot_manager(num_bots=0)
        assert manager.get_bot_ids() == []

    def test_get_bot_task_returns_none(self) -> None:
        manager = _make_bot_manager()
        assert manager.get_bot_task("test") is None


class TestMultiBotDetection:
    """Test multi-bot detection via is_multi_bot property."""

    def test_zero_bots_not_multi(self) -> None:
        manager = _make_bot_manager(num_bots=0)
        assert manager.is_multi_bot is False

    def test_one_bot_not_multi(self) -> None:
        manager = _make_bot_manager(num_bots=1)
        assert manager.is_multi_bot is False

    def test_two_bots_is_multi(self) -> None:
        manager = _make_bot_manager(num_bots=2)
        assert manager.is_multi_bot is True

    def test_three_bots_is_multi(self) -> None:
        manager = _make_bot_manager(num_bots=3)
        assert manager.is_multi_bot is True

    def test_bot_count_reflects_registry(self) -> None:
        manager = _make_bot_manager(num_bots=0)
        manager._bot_instances["bot_a"] = MagicMock()
        manager._bot_instances["bot_b"] = MagicMock()
        assert manager.bot_count == 2
