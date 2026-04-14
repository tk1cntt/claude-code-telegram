"""Tests for TaskStatusReporter."""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bot.worker.status_reporter import TaskStatusReporter
from src.events.types import TaskStatusEvent


@pytest.fixture
def mock_worker_bot():
    """Mock worker bot with Telegram API bot."""
    bot = MagicMock()
    mock_bot_instance = MagicMock()
    mock_bot_instance.app.bot.send_message = AsyncMock(
        return_value=MagicMock(message_id=42)
    )
    mock_bot_instance.app.bot.edit_message_text = AsyncMock()
    return mock_bot_instance


@pytest.fixture
def mock_event_bus():
    """Mock EventBus with async publish."""
    bus = MagicMock()
    bus.publish = AsyncMock()
    return bus


class TestTaskStatusReporterLifecycle:
    """Test start/stop lifecycle."""

    async def test_start_creates_report_task(self, mock_worker_bot):
        """Start creates an asyncio.Task."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
            status_interval=30,
        )
        await reporter.start()
        assert reporter._report_task is not None
        assert reporter._running is True
        await reporter.stop()

    async def test_stop_cancels_report_task(self, mock_worker_bot):
        """Stop cancels the report task."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
            status_interval=1,  # short interval for testing
        )
        await reporter.start()
        assert reporter._running is True
        await reporter.stop()
        assert reporter._running is False


class TestTaskStatusReporterSend:
    """Test status message sending."""

    async def test_first_message_uses_send_message(self, mock_worker_bot):
        """First status uses send_message, stores message_id."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
        )
        reporter._start_time = time.monotonic()

        await reporter._send_status()

        mock_worker_bot.app.bot.send_message.assert_called_once()
        assert reporter._status_message_id == 42

    async def test_subsequent_messages_use_edit_message_text(self, mock_worker_bot):
        """Subsequent status updates use edit_message_text."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
        )
        reporter._start_time = time.monotonic()
        reporter._status_message_id = 42  # simulate first message already sent

        await reporter._send_status()

        mock_worker_bot.app.bot.edit_message_text.assert_called_once()
        mock_worker_bot.app.bot.send_message.assert_not_called()

    async def test_send_error_does_not_crash(self, mock_worker_bot):
        """Error in _send_status does not raise."""
        mock_worker_bot.app.bot.send_message = AsyncMock(
            side_effect=Exception("Telegram error")
        )
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
        )
        reporter._start_time = time.monotonic()

        # Should not raise
        await reporter._send_status()

    async def test_task_status_event_published_after_send(
        self, mock_worker_bot, mock_event_bus
    ):
        """TaskStatusEvent is published on event_bus after successful send."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
            event_bus=mock_event_bus,
            bot_id="coder",
        )
        reporter._start_time = time.monotonic()
        reporter._status_state = {
            "phase": "executing",
            "tool_name": "Write",
            "files_modified": ["src/main.py"],
        }

        await reporter._send_status()

        mock_event_bus.publish.assert_called_once()
        event = mock_event_bus.publish.call_args[0][0]
        assert isinstance(event, TaskStatusEvent)
        assert event.task_id == "task_001"
        assert event.worker_bot_id == "coder"
        assert event.phase == "executing"
        assert event.tool_name == "Write"


class TestTaskStatusReporterBuildStatus:
    """Test _build_status method."""

    def test_build_status_reads_from_status_state(self, mock_worker_bot):
        """_build_status reads phase, tool_name from shared dict."""
        status_state = {
            "phase": "executing",
            "tool_name": "Read",
            "files_modified": ["a.py"],
            "session_id": "sess_abc",
        }
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
            status_state=status_state,
        )
        reporter._start_time = time.monotonic()

        status = reporter._build_status()

        assert status["phase"] == "executing"
        assert status["tool_name"] == "Read"
        assert status["files_modified"] == ["a.py"]
        assert status["session_id"] == "sess_abc"
        assert status["task_id"] == "task_001"
        assert status["elapsed_seconds"] >= 0.0


class TestTaskStatusReporterFormat:
    """Test _format_status method."""

    def test_format_status_with_emoji_format(self, mock_worker_bot):
        """Status is formatted with emoji prefixes."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
            bot_id="coder",
        )

        status = {
            "task_id": "task_001",
            "phase": "executing",
            "tool_name": "Write",
            "files_modified": ["src/main.py"],
            "elapsed_seconds": 65.5,
        }

        text = reporter._format_status(status)

        assert "📋 Task: task_001" in text
        assert "⚙️ Worker: coder" in text
        assert "🔄 Phase: executing" in text
        assert "🔧 Current tool: Write" in text
        assert "📁 Files: src/main.py" in text
        assert "⏱️ Elapsed: 1m 5s" in text

    def test_format_status_truncates_long_file_list(self, mock_worker_bot):
        """Long file list is truncated at 5 with count."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
        )

        status = {
            "task_id": "task_001",
            "phase": "executing",
            "tool_name": "Write",
            "files_modified": [f"src/file_{i}.py" for i in range(8)],
            "elapsed_seconds": 10.0,
        }

        text = reporter._format_status(status)

        assert "+3 more" in text
        # Should contain the first 5 files
        assert "src/file_0.py" in text

    def test_format_status_shows_idle_for_empty_tool(self, mock_worker_bot):
        """Empty tool_name shows 'idle'."""
        reporter = TaskStatusReporter(
            worker_bot=mock_worker_bot,
            task_id="task_001",
            boss_chat_id=12345,
        )

        status = {
            "task_id": "task_001",
            "phase": "starting",
            "tool_name": "",
            "files_modified": [],
            "elapsed_seconds": 0.0,
        }

        text = reporter._format_status(status)

        assert "Current tool: idle" in text
        assert "Files: none" in text
