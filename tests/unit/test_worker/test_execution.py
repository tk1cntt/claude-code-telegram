"""Tests for WorkerExecutor — timeout, concurrency control, and result publishing."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_claude_integration():
    """Mock ClaudeIntegration with async run_command returning a success response."""
    integration = MagicMock()
    mock_response = MagicMock()
    mock_response.session_id = "test-session"
    mock_response.content = "Task completed"
    mock_response.is_error = False
    mock_response.cost = 0.0
    mock_response.duration_ms = 100
    mock_response.num_turns = 1
    mock_response.tools_used = []
    mock_response.error_type = None
    run_command = AsyncMock(return_value=mock_response)
    integration.run_command = run_command
    return integration


@pytest.fixture
def mock_event_bus():
    """Mock EventBus with async publish method."""
    bus = MagicMock()
    bus.publish = AsyncMock()
    return bus


@pytest.fixture
def sample_task_data():
    """Sample task data dict matching the format from TaskDispatcher."""
    return {
        "task_id": "task-001",
        "type": "code",
        "description": "Write hello world",
        "skill_required": "python",
        "callback_chat_id": 12345,
        "approved_directory": "/tmp/test-worker",
        "bot_id": "coder",
        "parent_task_id": None,
    }


@pytest.fixture
def mock_storage():
    """Mock Storage with async db_manager."""
    storage = MagicMock()
    storage.db_manager = MagicMock()
    task_queue_repo = AsyncMock()
    task_queue_repo.get_task = AsyncMock(return_value=MagicMock())
    task_queue_repo.mark_completed = AsyncMock(return_value=True)
    task_queue_repo.mark_failed = AsyncMock(return_value=True)
    storage.task_queue_repository = task_queue_repo
    return storage
