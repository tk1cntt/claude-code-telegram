"""Pytest configuration and fixtures."""

from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture
def sample_user_id():
    """Sample Telegram user ID for testing."""
    return 123456789


@pytest.fixture
def sample_config():
    """Sample configuration for testing."""
    return {
        "telegram_bot_token": "test_token",
        "telegram_bot_username": "test_bot",
        "approved_directory": "/tmp/test_projects",
        "allowed_users": [123456789],
    }


@pytest.fixture
def mock_bot_instance():
    """Mock ClaudeCodeBot with minimal attributes for testing."""
    bot = MagicMock()
    bot.settings = MagicMock()
    bot.settings.agentic_mode = True
    bot.settings.webhook_url = None
    bot.deps = {}
    bot.app = None
    bot.is_running = False
    bot.feature_registry = None
    return bot


@pytest.fixture
def event_bus_instance():
    """Real EventBus instance for integration tests."""
    from src.events.bus import EventBus

    return EventBus()
