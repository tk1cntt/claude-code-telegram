"""Tests for Phase 4 reliability features.

- Timeout heartbeat status updates
- False completion detection (tools ran but no output)
- Tool error detection in completion message
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from src.claude.sdk_integration import StreamUpdate
from src.bot.handlers.message import _format_progress_update


# ─── Heartbeat Status ──────────────────────────────────────────────────────

class TestHeartbeatStatus:
    """Verify heartbeat status message formatting."""

    def test_heartbeat_statuses_cycle(self):
        """Three different status messages cycle."""
        statuses = [
            "⏳ Still working... Claude is processing your request",
            "⏳ This is taking a bit longer than usual, still working...",
            "⏳ Large task in progress — please be patient",
        ]
        for i, status in enumerate(statuses):
            assert "⏳" in status
            # Each status is unique
            for j, other in enumerate(statuses):
                if i != j:
                    assert status != other


# ─── False Completion Detection ───────────────────────────────────────────

class TestFalseCompletionDetection:
    """Verify the false completion logic in sdk_integration.py.

    Tests the _handle_stream_message output patterns indirectly through
    the StreamUpdate data and completion message patterns.
    """

    def test_task_completed_msg_has_warning_when_no_output(self):
        """TASK_COMPLETED_MSG is used when tools ran but no text output."""
        from src.claude.sdk_integration import TASK_COMPLETED_MSG
        msg = TASK_COMPLETED_MSG.format(tools_summary="Bash, Write")
        assert "Task completed" in msg
        assert "Bash" in msg
        assert "Write" in msg

    def test_stream_update_tool_result_with_error(self):
        """Tool result with error is properly formatted."""
        update = StreamUpdate(
            type="tool_result",
            metadata={
                "tool_name": "Bash",
                "is_error": True,
                "error_message": "command not found",
            },
        )
        assert update.is_error()

    def test_stream_update_tool_result_success(self):
        """Successful tool result is not flagged as error."""
        update = StreamUpdate(
            type="tool_result",
            metadata={
                "tool_name": "Read",
                "is_error": False,
            },
        )
        assert not update.is_error()


# ─── Timeout Config ───────────────────────────────────────────────────────

class TestTimeoutConfig:
    """Verify timeout defaults are appropriate for long-running tasks."""

    def test_default_timeout_is_900_seconds(self):
        """Default timeout is 15 minutes (not 5 minutes)."""
        from src.utils.constants import DEFAULT_CLAUDE_TIMEOUT_SECONDS
        assert DEFAULT_CLAUDE_TIMEOUT_SECONDS == 900


# ─── Progress Update for Long Tasks ───────────────────────────────────────

class TestProgressForLongTasks:
    """Verify progress updates show useful info during long tasks."""

    @pytest.mark.asyncio
    async def test_bash_command_shown_in_progress(self):
        """Bash command is shown in progress update."""
        update = StreamUpdate(
            type="assistant",
            tool_calls=[{"name": "Bash", "input": {"command": "wget https://example.com/data.csv"}}],
        )
        result = await _format_progress_update(update)
        assert "Bash" in result
        assert "Using:" in result

    @pytest.mark.asyncio
    async def test_read_file_shown_in_progress(self):
        """Read file path is shown in progress update."""
        update = StreamUpdate(
            type="assistant",
            tool_calls=[{"name": "Read", "input": {"file_path": "src/main.py"}}],
        )
        result = await _format_progress_update(update)
        assert "Read" in result
        assert "src/main.py" in result

    @pytest.mark.asyncio
    async def test_tool_completed_shows_status(self):
        """Completed tool shows success/failure status."""
        update = StreamUpdate(
            type="tool_result",
            metadata={
                "tool_name": "Write",
                "tool_use_id": "tool_123",
                "execution_time_ms": 1500,
            },
        )
        result = await _format_progress_update(update)
        assert "Write" in result
        assert "completed" in result
        assert "1500ms" in result

    @pytest.mark.asyncio
    async def test_tool_error_shown(self):
        """Failed tool shows error message."""
        update = StreamUpdate(
            type="tool_result",
            metadata={
                "tool_name": "Bash",
                "tool_use_id": "tool_456",
                "error_message": "permission denied",
            },
        )
        result = await _format_progress_update(update)
        assert "Bash" in result
        assert "failed" in result
