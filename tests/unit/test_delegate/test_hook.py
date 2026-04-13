"""Tests for delegate_task PreToolUse hook."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.claude.tools.hook import make_delegate_task_hook


@pytest.fixture
def mock_persistent_queue():
    """Mock PersistentQueue."""
    queue = AsyncMock()
    queue.enqueue = AsyncMock()
    return queue


@pytest.fixture
def mock_agent_registry():
    """Mock AgentRegistry."""
    registry = MagicMock()
    registry.find_workers_by_skill = MagicMock(return_value=["qa"])
    registry.get_workers = MagicMock(return_value={"coder": MagicMock(), "researcher": MagicMock(), "qa": MagicMock()})
    return registry


@pytest.mark.asyncio
async def test_hook_delegates_task_successfully(mock_persistent_queue, mock_agent_registry):
    """Hook enqueues task and returns success message."""
    hook = make_delegate_task_hook(
        persistent_queue=mock_persistent_queue,
        agent_registry=mock_agent_registry,
        boss_chat_id=12345,
    )

    input_data = {
        "tool_name": "delegate_task",
        "tool_input": {
            "skill": "unit_testing",
            "description": "Write tests for auth module",
            "timeout_seconds": 1800,
        },
    }

    result = await hook(input_data, "tool_use_123", {})

    assert result is not None
    assert result["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert result["hookSpecificOutput"]["toolResult"]["content"][0]["type"] == "text"
    result_text = result["hookSpecificOutput"]["toolResult"]["content"][0]["text"]
    assert "task_" in result_text
    assert "qa" in result_text
    assert "unit_testing" in result_text
    mock_persistent_queue.enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_hook_ignores_non_delegate_task(mock_persistent_queue, mock_agent_registry):
    """Hook returns empty dict for other tools."""
    hook = make_delegate_task_hook(
        persistent_queue=mock_persistent_queue,
        agent_registry=mock_agent_registry,
        boss_chat_id=12345,
    )

    input_data = {
        "tool_name": "Bash",
        "tool_input": {"command": "echo hello"},
    }

    result = await hook(input_data, None, {})

    assert result == {}
    mock_persistent_queue.enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_hook_returns_error_when_no_workers_available(mock_persistent_queue, mock_agent_registry):
    """Hook returns error message when no workers match skill."""
    mock_agent_registry.find_workers_by_skill = MagicMock(return_value=[])

    hook = make_delegate_task_hook(
        persistent_queue=mock_persistent_queue,
        agent_registry=mock_agent_registry,
        boss_chat_id=12345,
    )

    input_data = {
        "tool_name": "delegate_task",
        "tool_input": {
            "skill": "quantum_computing",
            "description": "Do something impossible",
        },
    }

    result = await hook(input_data, None, {})

    assert result is not None
    result_text = result["hookSpecificOutput"]["toolResult"]["content"][0]["text"]
    assert "No worker bot available" in result_text
    mock_persistent_queue.enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_hook_handles_enqueue_exception(mock_persistent_queue, mock_agent_registry):
    """Hook returns error message when enqueue fails."""
    mock_persistent_queue.enqueue.side_effect = Exception("DB connection lost")

    hook = make_delegate_task_hook(
        persistent_queue=mock_persistent_queue,
        agent_registry=mock_agent_registry,
        boss_chat_id=12345,
    )

    input_data = {
        "tool_name": "delegate_task",
        "tool_input": {
            "skill": "unit_testing",
            "description": "Write tests",
        },
    }

    result = await hook(input_data, None, {})

    assert result is not None
    result_text = result["hookSpecificOutput"]["toolResult"]["content"][0]["text"]
    assert "Failed to delegate task" in result_text
