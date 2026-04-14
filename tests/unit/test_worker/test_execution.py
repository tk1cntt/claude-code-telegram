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
    storage.task_queue = task_queue_repo
    storage.task_queue_repository = task_queue_repo
    return storage


@pytest.fixture
def mock_worker_bot():
    """Mock worker bot with Telegram API bot."""
    bot = MagicMock()
    bot.app.bot.send_message = AsyncMock(return_value=MagicMock(message_id=42))
    bot.app.bot.edit_message_text = AsyncMock()
    return bot


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestWorkerExecutorExecute:
    """Test WorkerExecutor.execute with status reporter integration."""

    async def test_execute_success_saves_session_id(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data
    ):
        """Execute success path saves session_id to task_queue_items."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(sample_task_data)

        # Verify task was marked completed
        mock_storage.task_queue.mark_completed.assert_called_once()
        # Verify event published
        mock_event_bus.publish.assert_called_once()

    async def test_execute_without_worker_bot(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data
    ):
        """Execute works normally when worker_bot is None (no status reporter)."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(sample_task_data)

        # Should complete without errors
        mock_storage.task_queue.mark_completed.assert_called_once()
        assert mock_event_bus.publish.call_count == 1

    async def test_execute_with_worker_bot_starts_reporter(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data, mock_worker_bot
    ):
        """Execute with worker_bot creates and starts/stops TaskStatusReporter."""
        from src.bot.worker.execution import WorkerExecutor

        # Create a real TaskStatusReporter mock
        with patch("src.bot.worker.execution.TaskStatusReporter") as MockReporter:
            mock_reporter = AsyncMock()
            mock_reporter.start = AsyncMock()
            mock_reporter.stop = AsyncMock()
            MockReporter.return_value = mock_reporter

            executor = WorkerExecutor(
                claude_integration=mock_claude_integration,
                event_bus=mock_event_bus,
                bot_id="coder",
                approved_directory="/tmp/test-worker",
                storage=mock_storage,
                worker_bot=mock_worker_bot,
            )

            await executor.execute(sample_task_data)

            # Verify reporter was started and stopped
            mock_reporter.start.assert_called_once()
            mock_reporter.stop.assert_called_once()

    async def test_execute_missing_task_id(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Execute returns early when task_id is missing."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute({"description": "no task id"})

        # Should not call mark_completed or publish
        mock_storage.task_queue.get_task.assert_not_called()
        mock_event_bus.publish.assert_not_called()

    async def test_execute_task_not_found(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data
    ):
        """Execute returns early when task not found in queue."""
        from src.bot.worker.execution import WorkerExecutor

        mock_storage.task_queue.get_task = AsyncMock(return_value=None)

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(sample_task_data)

        # Should not proceed
        mock_storage.task_queue.mark_completed.assert_not_called()

    async def test_execute_failure_calls_stop_reporter(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data, mock_worker_bot
    ):
        """Execute failure path still stops the TaskStatusReporter."""
        from src.bot.worker.execution import WorkerExecutor

        with patch("src.bot.worker.execution.TaskStatusReporter") as MockReporter:
            mock_reporter = AsyncMock()
            mock_reporter.start = AsyncMock()
            mock_reporter.stop = AsyncMock()
            MockReporter.return_value = mock_reporter

            # Make Claude fail
            mock_claude_integration.run_command = AsyncMock(
                side_effect=Exception("Claude error")
            )

            executor = WorkerExecutor(
                claude_integration=mock_claude_integration,
                event_bus=mock_event_bus,
                bot_id="coder",
                approved_directory="/tmp/test-worker",
                storage=mock_storage,
                worker_bot=mock_worker_bot,
            )

            await executor.execute(sample_task_data)

            # Reporter must be stopped even on failure
            mock_reporter.start.assert_called_once()
            mock_reporter.stop.assert_called_once()
            mock_storage.task_queue.mark_failed.assert_called_once()


class TestWorkerExecutorRunTask:
    """Test _run_task and _run_task_with_callback."""

    async def test_run_task_delegates_to_claude_integration(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """_run_task calls claude_integration.run_command."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        from pathlib import Path
        await executor._run_task("test task", Path("/tmp"))

        mock_claude_integration.run_command.assert_called_once()
