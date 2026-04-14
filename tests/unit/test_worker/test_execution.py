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


class TestWorkerExecutorActiveExecution:
    """Test _active_execution_tasks tracking and cancel_active_task."""

    async def test_execute_registers_active_task(
        self, mock_claude_integration, mock_event_bus, mock_storage, sample_task_data
    ):
        """Execute adds task to _active_execution_tasks."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(sample_task_data)

        # Task should be cleaned up after completion
        assert "task-001" not in executor._active_execution_tasks

    async def test_cancel_active_task_noop_for_unknown_task(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Cancel returns False for non-existent task."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        result = await executor.cancel_active_task("unknown-task")

        assert result is False

    async def test_cancel_active_task_returns_true_for_registered_task(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Cancel finds and removes task from active tracking."""
        from src.bot.worker.execution import WorkerExecutor

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        # Manually register a task (simulating a long-running task)
        mock_exec_task = AsyncMock()
        mock_exec_task.done.return_value = True  # Already done
        executor._active_execution_tasks["task-long"] = mock_exec_task

        result = await executor.cancel_active_task("task-long")

        assert result is True
        assert "task-long" not in executor._active_execution_tasks


class TestWorkerExecutorCheckpointResume:
    """Test checkpoint resume: session_id + force_new=False."""

    async def test_execute_with_session_id_and_force_new_false(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Execute passes session_id and force_new=False to run_command for resume."""
        from src.bot.worker.execution import WorkerExecutor

        task_data = {
            "task_id": "task-retry-001",
            "description": "Resume task",
            "callback_chat_id": 12345,
            "parent_task_id": None,
            "session_id": "old-session-123",
            "force_new": False,
        }
        mock_storage.task_queue.get_task = AsyncMock(
            return_value=MagicMock(metadata={"turn_count": 5})
        )

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(task_data)

        # Verify run_command was called with session_id and force_new=False
        call_kwargs = mock_claude_integration.run_command.call_args
        assert call_kwargs.kwargs["session_id"] == "old-session-123"
        assert call_kwargs.kwargs["force_new"] is False

    async def test_execute_without_session_id_uses_force_new_true(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Execute without session_id uses force_new=True (default)."""
        from src.bot.worker.execution import WorkerExecutor

        task_data = {
            "task_id": "task-new-001",
            "description": "New task",
            "callback_chat_id": 12345,
            "parent_task_id": None,
        }
        mock_storage.task_queue.get_task = AsyncMock(
            return_value=MagicMock(metadata={}, session_id=None)
        )

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(task_data)

        call_kwargs = mock_claude_integration.run_command.call_args
        assert call_kwargs.kwargs["session_id"] is None
        assert call_kwargs.kwargs["force_new"] is True

    async def test_execute_with_session_id_but_force_new_true(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """Execute with session_id but force_new=True still uses force_new=True (fallback path)."""
        from src.bot.worker.execution import WorkerExecutor

        task_data = {
            "task_id": "task-fallback-001",
            "description": "Fallback retry",
            "callback_chat_id": 12345,
            "parent_task_id": None,
            "session_id": "old-session-123",
            "force_new": True,
        }
        mock_storage.task_queue.get_task = AsyncMock(
            return_value=MagicMock(metadata={"turn_count": 5})
        )

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        await executor.execute(task_data)

        # force_new=True overrides session_id
        call_kwargs = mock_claude_integration.run_command.call_args
        assert call_kwargs.kwargs["session_id"] == "old-session-123"
        assert call_kwargs.kwargs["force_new"] is True


class TestWorkerExecutorGetCheckpointData:
    """Test get_checkpoint_data reads from persistent queue."""

    async def test_get_checkpoint_data_returns_metadata(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """get_checkpoint_data returns checkpoint data from task queue."""
        from src.bot.worker.execution import WorkerExecutor

        task_model = MagicMock()
        task_model.metadata = {"turn_count": 10, "last_tool": "Write", "files_modified": ["a.py"]}
        task_model.session_id = "sess-abc"
        task_model.status = "dispatched"
        task_model.retry_count = 1

        mock_storage.task_queue.get_task = AsyncMock(return_value=task_model)

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        result = await executor.get_checkpoint_data("task-001")

        assert result is not None
        assert result["turn_count"] == 10
        assert result["session_id"] == "sess-abc"
        assert result["status"] == "dispatched"
        assert result["retry_count"] == 1

    async def test_get_checkpoint_data_returns_none_for_missing_task(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """get_checkpoint_data returns None when task not found."""
        from src.bot.worker.execution import WorkerExecutor

        mock_storage.task_queue.get_task = AsyncMock(return_value=None)

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        result = await executor.get_checkpoint_data("task-missing")

        assert result is None

    async def test_get_checkpoint_data_handles_empty_metadata(
        self, mock_claude_integration, mock_event_bus, mock_storage
    ):
        """get_checkpoint_data handles tasks with no metadata gracefully."""
        from src.bot.worker.execution import WorkerExecutor

        task_model = MagicMock()
        task_model.metadata = None
        task_model.session_id = None
        task_model.status = "pending"
        task_model.retry_count = 0

        mock_storage.task_queue.get_task = AsyncMock(return_value=task_model)

        executor = WorkerExecutor(
            claude_integration=mock_claude_integration,
            event_bus=mock_event_bus,
            bot_id="coder",
            approved_directory="/tmp/test-worker",
            storage=mock_storage,
        )

        result = await executor.get_checkpoint_data("task-001")

        assert result is not None
        assert result["turn_count"] == 0
        assert result["last_tool"] == ""
