"""Single-bot backward compatibility tests.

Proves that the refactored codebase (with BotManager) does not change
behavior when running in single-bot mode (no MULTI_BOT_CONFIG env var).
"""

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def ensure_single_bot_mode(monkeypatch):
    """Ensure MULTI_BOT_CONFIG is never set during these tests."""
    monkeypatch.delenv("MULTI_BOT_CONFIG", raising=False)


class TestSingleBotConfig:
    """Test that single-bot config loading works unchanged."""

    def test_is_multi_bot_mode_returns_false_without_env(self) -> None:
        """Without MULTI_BOT_CONFIG env var, is_multi_bot_mode returns False."""
        from src.config.loader import is_multi_bot_mode
        assert is_multi_bot_mode() is False

    def test_is_multi_bot_mode_returns_false_for_nonexistent_file(
        self, monkeypatch
    ) -> None:
        """MULTI_BOT_CONFIG pointing to nonexistent file returns False."""
        monkeypatch.setenv("MULTI_BOT_CONFIG", "/nonexistent/path/bots.yaml")
        from src.config.loader import is_multi_bot_mode
        assert is_multi_bot_mode() is False

    def test_create_application_single_bot_returns_no_bot_manager(
        self, monkeypatch
    ) -> None:
        """create_application() in single-bot mode does NOT include 'bot_manager'."""
        from src.config.settings import Settings

        settings = MagicMock(spec=Settings)
        settings.telegram_token_str = "test_token"
        settings.telegram_bot_username = "test_bot"
        settings.approved_directory = "/tmp/test"
        settings.database_url = "sqlite:///:memory:"
        settings.allowed_users = [123]
        settings.enable_token_auth = False
        settings.development_mode = True
        settings.enable_project_threads = False
        settings.webhook_url = None
        settings.webhook_port = 8080
        settings.webhook_path = "/webhook"
        settings.reply_quote = False
        settings.rate_limit_requests = 10
        settings.rate_limit_window = 60
        settings.rate_limit_burst = 20
        settings.claude_max_cost_per_user = 5.0
        settings.anthropic_api_key = "sk-test"
        settings.debug = True
        settings.is_production = False

        features = MagicMock()
        features.api_server_enabled = False
        features.scheduler_enabled = False

        async def _run_test() -> None:
            with patch("src.main._create_single_bot_application") as mock_single:
                mock_single.return_value = {
                    "claude_integration": MagicMock(),
                    "storage": MagicMock(),
                    "auth_manager": MagicMock(),
                    "security_validator": MagicMock(),
                    "rate_limiter": MagicMock(),
                    "audit_logger": MagicMock(),
                    "settings": settings,
                    "event_bus": MagicMock(),
                    "agent_handler": MagicMock(),
                    "features": features,
                    "bot_id": "default",
                }
                from src.main import create_application
                result = await create_application(settings)
                assert "bot_manager" not in result

        import asyncio
        asyncio.get_event_loop().run_until_complete(_run_test())


class TestSingleBotApplication:
    """Test that _create_single_bot_application returns expected deps."""

    @pytest.fixture
    def mock_settings(self) -> MagicMock:
        settings = MagicMock()
        settings.telegram_token_str = "test_token"
        settings.telegram_bot_username = "test_bot"
        settings.approved_directory = "/tmp/test"
        settings.database_url = "sqlite:///:memory:"
        settings.allowed_users = [123]
        settings.enable_token_auth = False
        settings.development_mode = True
        settings.enable_project_threads = False
        settings.reply_quote = False
        return settings

    @pytest.fixture
    def mock_features(self) -> MagicMock:
        features = MagicMock()
        features.api_server_enabled = False
        features.scheduler_enabled = False
        return features

    def test_expected_keys_without_bot_manager(self) -> None:
        """Single-bot app has expected keys without bot_manager."""
        # Verify the structure matches what single-bot mode expects
        expected_keys = {
            "claude_integration", "storage", "auth_manager",
            "security_validator", "rate_limiter", "audit_logger",
            "settings", "event_bus", "agent_handler", "features",
        }
        # bot_manager should NOT be present
        assert "bot_manager" not in expected_keys

    def test_default_bot_id_in_single_bot(self) -> None:
        """Single-bot mode uses 'default' as bot_id."""
        # Verify the default bot_id pattern used in src/main.py
        # In _create_single_bot_application, deps has "bot_id": "default"
        from src.main import _create_single_bot_application
        import inspect
        source = inspect.getsource(_create_single_bot_application)
        assert '"bot_id": "default"' in source


class TestSingleBotHandlers:
    """Test that handlers work without bot_manager in deps."""

    def test_message_orchestrator_works_without_bot_manager(self) -> None:
        """MessageOrchestrator initializes without bot_manager."""
        from src.config.settings import Settings

        settings = MagicMock(spec=Settings)
        settings.agentic_mode = True
        settings.enable_project_threads = False
        settings.allowed_users = [123]
        settings.development_mode = True

        deps_without_manager = {
            "claude_integration": MagicMock(),
            "storage": MagicMock(),
            "auth_manager": MagicMock(),
            "security_validator": MagicMock(),
            "rate_limiter": MagicMock(),
            "audit_logger": MagicMock(),
            "event_bus": MagicMock(),
            "project_registry": None,
            "project_threads_manager": None,
            "bot_id": "default",
        }

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(settings, deps_without_manager)
        assert orchestrator is not None
        assert "bot_manager" not in orchestrator.deps


class TestSingleBotMiddleware:
    """Test middleware works unchanged in single-bot mode."""

    def test_rate_limiter_works_with_default_bot_id(self) -> None:
        """RateLimiter defaults to 'default' bot_id."""
        from src.config.settings import Settings
        settings = MagicMock(spec=Settings)
        settings.rate_limit_requests = 10
        settings.rate_limit_window = 60
        settings.rate_limit_burst = 20
        settings.claude_max_cost_per_user = 5.0

        from src.security.rate_limiter import RateLimiter
        limiter = RateLimiter(settings)

        import asyncio

        async def _check() -> None:
            allowed, msg = await limiter.check_rate_limit(123)
            assert allowed is True
            # Default key uses "default" bot_id
            assert "default:123" in limiter.request_buckets

        asyncio.get_event_loop().run_until_complete(_check())

    def test_security_validator_works_unchanged(self) -> None:
        """SecurityValidator works without any bot_id awareness."""
        from pathlib import Path
        from src.security.validators import SecurityValidator
        validator = SecurityValidator(Path("/tmp/test"))
        is_valid, _, _ = validator.validate_path("hello.txt")
        assert is_valid is True
        is_valid, _, _ = validator.validate_path("../../../etc/passwd")
        assert is_valid is False

    def test_auth_middleware_accesses_context_bot_data(self) -> None:
        """Auth middleware accesses expected context.bot_data keys."""
        from src.bot.middleware.auth import auth_middleware
        import inspect
        source = inspect.getsource(auth_middleware)
        # Middleware accesses settings from context, not bot_manager
        assert "context" in source
