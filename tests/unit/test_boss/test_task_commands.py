"""Tests for task management commands in orchestrator."""

from datetime import UTC, datetime, timedelta
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config.settings import Settings


@pytest.fixture
def mock_settings() -> MagicMock:
    s = MagicMock(spec=Settings)
    s.agentic_mode = True
    s.approved_directory = MagicMock()
    s.verbose_level = 1
    s.enable_project_threads = False
    s.enable_custom_tools = False
    s.enable_stream_drafts = False
    return s


@pytest.fixture
def mock_persistent_queue() -> MagicMock:
    pq = MagicMock()
    pq.get_active_tasks.return_value = {
        "task_001": "active",
        "task_002": "active",
    }
    pq.size.return_value = 0
    pq.mark_failed = AsyncMock()
    return pq


@pytest.fixture
def mock_boss_monitor() -> AsyncMock:
    monitor = AsyncMock()
    return monitor


@pytest.fixture
def mock_task_dispatcher() -> MagicMock:
    td = MagicMock()
    td._timeout_manager = MagicMock()
    td._timeout_manager.cancel_timeout = MagicMock()
    td._notify_user = AsyncMock()
    return td


@pytest.fixture
def bot_data(
    mock_persistent_queue: MagicMock,
    mock_boss_monitor: AsyncMock,
    mock_task_dispatcher: MagicMock,
) -> Dict[str, Any]:
    return {
        "persistent_queue": mock_persistent_queue,
        "boss_task_monitor": mock_boss_monitor,
        "task_dispatcher": mock_task_dispatcher,
    }


@pytest.fixture
def update() -> MagicMock:
    u = MagicMock()
    u.message = MagicMock()
    u.message.text = "/tasks"
    u.message.reply_text = AsyncMock()
    u.callback_query = None
    u.effective_user = MagicMock()
    u.effective_user.id = 12345
    return u


@pytest.fixture
def context(bot_data: Dict[str, Any]) -> MagicMock:
    c = MagicMock()
    c.bot_data = bot_data
    c.user_data = {}
    return c


class TestTasksListCommand:
    """Tests for /tasks command."""

    async def test_queue_not_initialized(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        context.bot_data.pop("persistent_queue")
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.tasks_list_command(update, context)
        update.message.reply_text.assert_called_once_with("Task queue not initialized.")

    async def test_empty_queue(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        mock_persistent_queue.get_active_tasks.return_value = {}
        mock_persistent_queue.size.return_value = 0

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.tasks_list_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "No tasks in queue" in call_args

    async def test_active_tasks_listed(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        mock_persistent_queue.get_active_tasks.return_value = {
            "task_abc123": "active",
        }

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.tasks_list_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "task_abc" in call_args
        assert "active" in call_args


class TestTaskStatusCommand:
    """Tests for /task_status command."""

    async def test_no_args_shows_usage(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/task_status"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.task_status_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "Usage" in call_args
        assert "/task_status" in call_args

    async def test_active_task_status(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_boss_monitor: AsyncMock, mock_persistent_queue: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator
        from src.storage.models import TaskStatusHistoryModel

        update.message.text = "/task_status task_001"
        status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            tool_name="Write",
            elapsed_seconds=30.0,
            session_id="sess_abc",
            timestamp=datetime.now(UTC),
        )
        mock_boss_monitor.get_task_status.return_value = status

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.task_status_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "task_001" in call_args
        assert "coder" in call_args
        assert "executing" in call_args


class TestRetryCommand:
    """Tests for /retry command."""

    async def test_no_args_shows_usage(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/retry"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.retry_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "Usage" in call_args

    async def test_task_not_found(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/retry unknown_task"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.retry_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "not found" in call_args

    async def test_retry_existing_task(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock, mock_task_dispatcher: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/retry task_001"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.retry_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "marked for retry" in call_args


class TestCancelCommand:
    """Tests for /cancel command."""

    async def test_no_args_shows_usage(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/cancel"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.cancel_command(update, context)
        call_args = update.message.reply_text.call_args[0][0]
        assert "Usage" in call_args

    async def test_cancel_existing_task(
        self, mock_settings: MagicMock, update: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock, mock_task_dispatcher: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update.message.text = "/cancel task_001"
        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator.cancel_command(update, context)

        mock_persistent_queue.mark_failed.assert_called_once_with("task_001")
        mock_task_dispatcher._timeout_manager.cancel_timeout.assert_called_once_with("task_001")


class TestStatusCallbackHandlers:
    """Tests for status_retry:, status_cancel:, status_details: callbacks."""

    async def test_retry_callback(
        self, mock_settings: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock, mock_task_dispatcher: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update = MagicMock()
        query = MagicMock()
        query.data = "status_retry:task_001"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator._handle_status_callback(update, context)

        query.edit_message_text.assert_called_once()
        call_args = query.edit_message_text.call_args[0][0]
        assert "queued for retry" in call_args

    async def test_cancel_callback(
        self, mock_settings: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock, mock_task_dispatcher: MagicMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator

        update = MagicMock()
        query = MagicMock()
        query.data = "status_cancel:task_001"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator._handle_status_callback(update, context)

        query.edit_message_text.assert_called_once()
        call_args = query.edit_message_text.call_args[0][0]
        assert "cancelled" in call_args

    async def test_details_callback(
        self, mock_settings: MagicMock, context: MagicMock,
        mock_persistent_queue: MagicMock, mock_boss_monitor: AsyncMock,
    ) -> None:
        from src.bot.orchestrator import MessageOrchestrator
        from src.storage.models import TaskStatusHistoryModel

        update = MagicMock()
        query = MagicMock()
        query.data = "status_details:task_001"
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update.callback_query = query

        status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            tool_name="Write",
            files_modified=["src/main.py"],
            elapsed_seconds=30.0,
            session_id="sess_abc",
            timestamp=datetime.now(UTC),
        )
        mock_boss_monitor.get_task_status.return_value = status

        orchestrator = MessageOrchestrator(mock_settings, {})
        await orchestrator._handle_status_callback(update, context)

        query.edit_message_text.assert_called_once()
        call_args = query.edit_message_text.call_args[0][0]
        assert "Task Details" in call_args
        assert "coder" in call_args
        assert "executing" in call_args
