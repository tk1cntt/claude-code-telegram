"""Tests for WorkerHealthMonitor and BossHealthChecker."""

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture
def mock_event_bus():
    """Mock EventBus with async publish method."""
    bus = MagicMock()
    bus.publish = AsyncMock()
    return bus


@pytest.fixture
def health_monitor(mock_event_bus):
    """Create a WorkerHealthMonitor instance for testing."""
    from src.bot.worker.health_monitor import WorkerHealthMonitor

    return WorkerHealthMonitor(
        bot_id="coder",
        event_bus=mock_event_bus,
        approved_directory="/tmp/test",
    )


@pytest.fixture
def mock_update(text: str = ""):
    """Create a mock Update with the given message text."""
    update = MagicMock()
    message = MagicMock()
    message.text = text
    update.message = message
    return update


@pytest.fixture
def mock_context():
    """Create a mock context with bot_data containing boss_chat_id."""
    context = MagicMock()
    context.bot_data = {"boss_chat_id": 999}
    context.bot = AsyncMock()
    context.bot.send_message = AsyncMock()
    return context


# ---------------------------------------------------------------------------
# WorkerHealthMonitor Tests
# ---------------------------------------------------------------------------


async def test_worker_health_monitor_replies_to_health_check(
    health_monitor, mock_context
):
    """Health check message triggers a JSON response."""
    text = json.dumps({
        "type": "health_check",
        "timestamp": "2026-04-13T00:00:00+00:00",
    })
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    await health_monitor.handle_message(mock_update_instance, mock_context)

    mock_context.bot.send_message.assert_called_once()
    call_args = mock_context.bot.send_message.call_args
    assert call_args.kwargs["chat_id"] == 999

    response = json.loads(call_args.kwargs["text"])
    assert response["type"] == "health_response"
    assert response["bot_id"] == "coder"
    assert response["status"] == "idle"


async def test_worker_health_monitor_ignores_non_health_messages(
    health_monitor, mock_context
):
    """Non-health-check messages are silently ignored."""
    text = "Hello world"
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    await health_monitor.handle_message(mock_update_instance, mock_context)

    mock_context.bot.send_message.assert_not_called()


async def test_worker_health_monitor_tracks_active_tasks(health_monitor):
    """mark_task_active and mark_task_complete update status correctly."""
    health_monitor.mark_task_active("task-001")
    assert health_monitor._status == "working"
    assert len(health_monitor._active_tasks) == 1

    health_monitor.mark_task_complete("task-001")
    assert health_monitor._status == "idle"
    assert len(health_monitor._active_tasks) == 0
    assert health_monitor._last_completed_at is not None


async def test_worker_health_report_includes_active_task_count(
    health_monitor, mock_context
):
    """Health response includes correct active_tasks count."""
    health_monitor.mark_task_active("task-001")
    health_monitor.mark_task_active("task-002")

    text = json.dumps({
        "type": "health_check",
        "timestamp": "2026-04-13T00:00:00+00:00",
    })
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    await health_monitor.handle_message(mock_update_instance, mock_context)

    call_args = mock_context.bot.send_message.call_args
    response = json.loads(call_args.kwargs["text"])
    assert response["active_tasks"] == 2


async def test_worker_health_monitor_handles_missing_boss_chat_id(
    health_monitor, mock_event_bus
):
    """Missing boss_chat_id logs a warning and does not crash."""
    context = MagicMock()
    context.bot_data = {}
    context.bot = AsyncMock()
    context.bot.send_message = AsyncMock()

    text = json.dumps({
        "type": "health_check",
        "timestamp": "2026-04-13T00:00:00+00:00",
    })
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    # Should not raise
    await health_monitor.handle_message(mock_update_instance, context)
    context.bot.send_message.assert_not_called()


async def test_worker_health_monitor_ignores_invalid_json(
    health_monitor, mock_context
):
    """Malformed JSON starting with health_check prefix is silently ignored."""
    text = '{"type": "health_check", invalid json here}'
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    await health_monitor.handle_message(mock_update_instance, mock_context)
    mock_context.bot.send_message.assert_not_called()


async def test_worker_health_monitor_includes_last_completed_at(
    health_monitor, mock_context
):
    """After completing a task, health response includes last_task_completed_at."""
    health_monitor.mark_task_active("task-001")
    health_monitor.mark_task_complete("task-001")

    text = json.dumps({
        "type": "health_check",
        "timestamp": "2026-04-13T00:00:00+00:00",
    })
    mock_update_instance = MagicMock()
    mock_update_instance.message = MagicMock()
    mock_update_instance.message.text = text

    await health_monitor.handle_message(mock_update_instance, mock_context)

    call_args = mock_context.bot.send_message.call_args
    response = json.loads(call_args.kwargs["text"])
    assert response["last_task_completed_at"] is not None


# ---------------------------------------------------------------------------
# BossHealthChecker Tests
# ---------------------------------------------------------------------------


async def test_boss_health_checker_start_stop():
    """start() sets _running=True, stop() sets _running=False."""
    from src.bot.worker.health_monitor import BossHealthChecker

    mock_registry = MagicMock()
    mock_registry.get_workers.return_value = {}

    mock_manager = MagicMock()

    checker = BossHealthChecker(
        agent_registry=mock_registry,
        bot_manager=mock_manager,
        persistent_queue=MagicMock(),
        check_interval=60,
    )

    await checker.start()
    assert checker._running is True
    assert checker._check_task is not None

    await checker.stop()
    assert checker._running is False


async def test_boss_health_checker_register_worker_chat_id():
    """register_worker_chat_id stores chat_id for a worker."""
    from src.bot.worker.health_monitor import BossHealthChecker

    mock_registry = MagicMock()
    mock_manager = MagicMock()

    checker = BossHealthChecker(
        agent_registry=mock_registry,
        bot_manager=mock_manager,
        persistent_queue=MagicMock(),
    )

    checker.register_worker_chat_id("coder", 123456)
    assert checker._worker_chat_ids["coder"] == 123456
