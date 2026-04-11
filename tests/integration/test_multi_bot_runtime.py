"""Multi-bot runtime integration tests.

Tests that verify BotManager wiring with 2 bots, proving isolation
of per-bot dependencies and shared services. Uses mocked Telegram API.
"""

from copy import copy
from datetime import UTC, datetime
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bot.manager import BotManager


def _make_multi_config(num_bots: int = 2) -> MagicMock:
    """Create a mock MultiBotConfig with the given number of bots."""
    bots = []
    for i in range(num_bots):
        bot_config = MagicMock()
        bot_config.id = f"bot_{i + 1}"
        bots.append(bot_config)

    multi_config = MagicMock()
    multi_config.bots = bots
    return multi_config


def _make_storage() -> MagicMock:
    """Create a mock Storage with db_manager."""
    storage = MagicMock()
    storage.db_manager = MagicMock()
    return storage


def _make_global_settings() -> MagicMock:
    """Create mock global Settings."""
    settings = MagicMock()
    settings.database_url = "sqlite:///:memory:"
    settings.allowed_users = [123]
    settings.enable_token_auth = False
    settings.development_mode = True
    settings.approved_directory = "/tmp/test"
    settings.rate_limit_requests = 10
    settings.rate_limit_window = 60
    settings.rate_limit_burst = 20
    settings.claude_max_cost_per_user = 5.0
    settings.anthropic_api_key = "sk-test"
    settings.anthropic_api_key_str = "sk-test"
    settings.debug = True
    settings.enable_project_threads = False
    return settings


class TestTwoBotInitialization:
    """Test that BotManager creates 2 separate bot instances."""

    def test_manager_creates_two_bot_instances(self) -> None:
        """BotManager tracks 2 bots in _bot_instances."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shared_bus = MagicMock()
        shared_validator = MagicMock()

        with patch("src.bot.manager.ClaudeCodeBot") as MockBot:
            MockBot.return_value = MagicMock()

            manager._create_bot_instance(
                bot_config=multi_config.bots[0],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )
            manager._create_bot_instance(
                bot_config=multi_config.bots[1],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

        assert manager.bot_count == 2
        assert "bot_1" in manager._bot_instances
        assert "bot_2" in manager._bot_instances

    def test_two_bots_have_different_object_ids(self) -> None:
        """Bot instances are different objects."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shared_bus = MagicMock()
        shared_validator = MagicMock()

        created_bots = []

        def capture_bot(*args, **kwargs):
            mock_bot = MagicMock()
            mock_bot.deps = kwargs.get("dependencies", {"bot_id": args[0].id if args else "unknown"})
            created_bots.append(mock_bot)
            return mock_bot

        with patch("src.bot.manager.ClaudeCodeBot", side_effect=capture_bot):
            manager._create_bot_instance(
                bot_config=multi_config.bots[0],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )
            manager._create_bot_instance(
                bot_config=multi_config.bots[1],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

        assert len(created_bots) == 2
        assert created_bots[0] is not created_bots[1]

    def test_two_bots_have_separate_deps_dicts(self) -> None:
        """Each bot gets its own deps dict."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shared_bus = MagicMock()
        shared_validator = MagicMock()

        created_deps = []

        def capture_bot(settings, deps):
            created_deps.append(deps)
            return MagicMock(deps=deps)

        with patch("src.bot.manager.ClaudeCodeBot", side_effect=capture_bot):
            manager._create_bot_instance(
                bot_config=multi_config.bots[0],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )
            manager._create_bot_instance(
                bot_config=multi_config.bots[1],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

        assert len(created_deps) == 2
        assert created_deps[0] is not created_deps[1]

    def test_health_registry_shows_two_entries(self) -> None:
        """After creating 2 bots, health registry has 2 entries."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shared_bus = MagicMock()
        shared_validator = MagicMock()

        with patch("src.bot.manager.ClaudeCodeBot", return_value=MagicMock()):
            manager._create_bot_instance(
                bot_config=multi_config.bots[0],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )
            manager._create_bot_instance(
                bot_config=multi_config.bots[1],
                settings=global_settings,
                storage=storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

        assert len(manager.health_registry) == 2
        assert "bot_1" in manager.health_registry
        assert "bot_2" in manager.health_registry


class TestTwoBotIsolation:
    """Test that per-bot and shared dependencies are properly isolated."""

    def _create_two_bots(self):
        """Helper to create a BotManager with 2 mocked bots."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shared_bus = MagicMock()
        shared_validator = MagicMock()
        shared_storage = storage
        shared_rate_limiter = MagicMock()
        shared_security = MagicMock()

        created_bots = {}

        def capture_bot(settings, deps):
            bot_id = deps.get("bot_id", "unknown")
            mock_bot = MagicMock()
            mock_bot.deps = deps
            created_bots[bot_id] = {"deps": deps, "bot": mock_bot}
            return mock_bot

        with patch("src.bot.manager.ClaudeCodeBot", side_effect=capture_bot):
            manager._create_bot_instance(
                bot_config=multi_config.bots[0],
                settings=global_settings,
                storage=shared_storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )
            manager._create_bot_instance(
                bot_config=multi_config.bots[1],
                settings=global_settings,
                storage=shared_storage,
                shared_bus=shared_bus,
                shared_validator=shared_validator,
            )

        return manager, created_bots, shared_bus, shared_validator, shared_storage

    def test_bot_a_orchestrator_different_from_bot_b(self) -> None:
        """Each bot gets its own MessageOrchestrator (via ClaudeCodeBot)."""
        manager, bots, *_ = self._create_two_bots()

        bot_a = bots["bot_1"]["bot"]
        bot_b = bots["bot_2"]["bot"]
        assert bot_a is not bot_b

    def test_bot_a_rate_limiter_different_from_bot_b(self) -> None:
        """Each bot gets its own RateLimiter instance."""
        manager, bots, *_ = self._create_two_bots()

        rl_a = bots["bot_1"]["deps"]["rate_limiter"]
        rl_b = bots["bot_2"]["deps"]["rate_limiter"]
        assert rl_a is not rl_b

    def test_bot_a_auth_manager_different_from_bot_b(self) -> None:
        """Each bot gets its own AuthenticationManager instance."""
        manager, bots, *_ = self._create_two_bots()

        auth_a = bots["bot_1"]["deps"]["auth_manager"]
        auth_b = bots["bot_2"]["deps"]["auth_manager"]
        assert auth_a is not auth_b

    def test_both_bots_share_same_event_bus(self) -> None:
        """Both bots share the same EventBus instance (D-04)."""
        manager, bots, shared_bus, *_ = self._create_two_bots()

        bus_a = bots["bot_1"]["deps"]["event_bus"]
        bus_b = bots["bot_2"]["deps"]["event_bus"]
        assert bus_a is shared_bus
        assert bus_b is shared_bus
        assert bus_a is bus_b

    def test_both_bots_share_same_security_validator(self) -> None:
        """Both bots share the same SecurityValidator (D-04)."""
        manager, bots, _, shared_validator, _ = self._create_two_bots()

        val_a = bots["bot_1"]["deps"]["security_validator"]
        val_b = bots["bot_2"]["deps"]["security_validator"]
        assert val_a is shared_validator
        assert val_b is shared_validator
        assert val_a is val_b

    def test_both_bots_share_same_storage(self) -> None:
        """Both bots share the same Storage instance (D-04)."""
        manager, bots, _, _, shared_storage = self._create_two_bots()

        store_a = bots["bot_1"]["deps"]["storage"]
        store_b = bots["bot_2"]["deps"]["storage"]
        assert store_a is shared_storage
        assert store_b is shared_storage
        assert store_a is store_b


class TestTwoBotShutdown:
    """Test that BotManager shutdown stops all bots correctly."""

    async def test_shutdown_stops_both_bots(self) -> None:
        """shutdown() calls stop() on both bot instances."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        # Manually populate bot instances with mock bots
        mock_bot_1 = AsyncMock()
        mock_bot_2 = AsyncMock()
        mock_bot_1.deps = {"claude_integration": MagicMock()}
        mock_bot_2.deps = {"claude_integration": MagicMock()}
        manager._bot_instances["bot_1"] = mock_bot_1
        manager._bot_instances["bot_2"] = mock_bot_2

        # Set health to running
        manager._update_health("bot_1", "running")
        manager._update_health("bot_2", "running")

        await manager.shutdown(shared_services={"claude_integration_factory": True})

        mock_bot_1.stop.assert_called_once()
        mock_bot_2.stop.assert_called_once()

    async def test_shutdown_health_shows_both_stopped(self) -> None:
        """After shutdown, both bots show 'stopped' in health registry."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        mock_bot_1 = AsyncMock()
        mock_bot_2 = AsyncMock()
        mock_bot_1.deps = {"claude_integration": MagicMock()}
        mock_bot_2.deps = {"claude_integration": MagicMock()}
        manager._bot_instances["bot_1"] = mock_bot_1
        manager._bot_instances["bot_2"] = mock_bot_2

        manager._update_health("bot_1", "running")
        manager._update_health("bot_2", "running")

        await manager.shutdown(shared_services={"claude_integration_factory": True})

        registry = manager.health_registry
        assert registry["bot_1"].status == "stopped"
        assert registry["bot_2"].status == "stopped"

    async def test_shutdown_order_bots_first_then_services(self) -> None:
        """Shutdown stops bots before shared services."""
        multi_config = _make_multi_config(2)
        storage = _make_storage()
        global_settings = _make_global_settings()

        manager = BotManager(
            multi_config=multi_config,
            global_settings=global_settings,
            storage=storage,
        )

        shutdown_order = []

        mock_integration = AsyncMock()
        original_shutdown = mock_integration.shutdown

        async def track_shutdown():
            shutdown_order.append("claude_integration")
            await original_shutdown()

        mock_integration.shutdown = track_shutdown

        mock_bot_1 = AsyncMock()
        mock_bot_2 = AsyncMock()
        mock_bot_1.deps = {"claude_integration": mock_integration}
        mock_bot_2.deps = {"claude_integration": mock_integration}

        async def track_bot_stop_1():
            shutdown_order.append("bot_1_stop")

        async def track_bot_stop_2():
            shutdown_order.append("bot_2_stop")

        mock_bot_1.stop = track_bot_stop_1
        mock_bot_2.stop = track_bot_stop_2

        manager._bot_instances["bot_1"] = mock_bot_1
        manager._bot_instances["bot_2"] = mock_bot_2
        manager._update_health("bot_1", "running")
        manager._update_health("bot_2", "running")

        await manager.shutdown(shared_services={"claude_integration_factory": True})

        # Bots should be stopped before integrations
        assert "bot_1_stop" in shutdown_order
        assert "bot_2_stop" in shutdown_order
        assert "claude_integration" in shutdown_order
        # Bot stops come before integration shutdown
        assert shutdown_order.index("bot_1_stop") < shutdown_order.index("claude_integration")
        assert shutdown_order.index("bot_2_stop") < shutdown_order.index("claude_integration")
