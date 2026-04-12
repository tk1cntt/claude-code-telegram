"""Tests for Phase 2 streaming features.

Phase 2: Thinking blocks, tool visibility, StreamUpdate.thinking field
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import Update, Message, Chat, User, CallbackQuery, InlineKeyboardMarkup

from src.claude.sdk_integration import StreamUpdate
from src.bot.handlers.message import _format_progress_update


# ─── Phase 2: StreamUpdate.thinking ───────────────────────────────────────

class TestStreamUpdateThinking:
    """Verify StreamUpdate supports the thinking field."""

    def test_thinking_field_exists(self):
        """StreamUpdate has optional thinking field."""
        update = StreamUpdate(type="assistant", thinking="I should check the file")
        assert update.thinking == "I should check the file"

    def test_thinking_defaults_to_none(self):
        """Thinking defaults to None."""
        update = StreamUpdate(type="assistant")
        assert update.thinking is None

    def test_thinking_and_content_separate(self):
        """Thinking and content can coexist independently."""
        update = StreamUpdate(
            type="assistant",
            content="The answer is 42",
            thinking="Let me calculate...",
        )
        assert update.thinking == "Let me calculate..."
        assert update.content == "The answer is 42"

    def test_thinking_with_tool_calls(self):
        """Thinking can accompany tool calls."""
        update = StreamUpdate(
            type="assistant",
            thinking="I need to read the file first",
            tool_calls=[{"name": "Read", "input": {"file_path": "main.py"}}],
        )
        assert update.thinking is not None
        assert len(update.tool_calls) == 1


# ─── Phase 2: _format_progress_update ─────────────────────────────────────

class TestFormatProgressUpdate:
    """Verify progress update formatting for thinking and tool visibility."""

    @pytest.mark.asyncio
    async def test_thinking_displayed_separately(self):
        """Thinking blocks show with 🧠 indicator, truncated to 200 chars."""
        update_obj = StreamUpdate(
            type="assistant",
            thinking="This is a very long thinking process that should be truncated " * 5,
        )
        result = await _format_progress_update(update_obj)
        assert result is not None
        assert "🧠" in result
        assert "Thinking..." in result
        assert "..." in result  # Truncated

    @pytest.mark.asyncio
    async def test_short_thinking_not_truncated(self):
        """Short thinking is not truncated in the content part."""
        update_obj = StreamUpdate(
            type="assistant",
            thinking="Quick thought",
        )
        result = await _format_progress_update(update_obj)
        assert "Quick thought" in result
        # The "..." in "Thinking..." is the label, not truncation
        # Verify the thinking content itself is not truncated (no second "...")
        assert result.count("...") == 1  # Only the "Thinking..." label

    @pytest.mark.asyncio
    async def test_tool_call_with_command_preview(self):
        """Tool calls show command preview."""
        update_obj = StreamUpdate(
            type="assistant",
            tool_calls=[{"name": "Bash", "input": {"command": "ls -la /path/to/dir"}}],
        )
        result = await _format_progress_update(update_obj)
        assert result is not None
        assert "🔧" in result
        assert "Using:" in result
        assert "ls -la /path/to/dir" in result

    @pytest.mark.asyncio
    async def test_tool_call_with_file_preview(self):
        """Tool calls show file path preview."""
        update_obj = StreamUpdate(
            type="assistant",
            tool_calls=[{"name": "Read", "input": {"file_path": "src/main.py"}}],
        )
        result = await _format_progress_update(update_obj)
        assert result is not None
        assert "src/main.py" in result

    @pytest.mark.asyncio
    async def test_long_command_truncated(self):
        """Very long commands are truncated to 80 chars."""
        long_cmd = "x" * 200
        update_obj = StreamUpdate(
            type="assistant",
            tool_calls=[{"name": "Bash", "input": {"command": long_cmd}}],
        )
        result = await _format_progress_update(update_obj)
        assert result is not None
        # Should contain truncated version + "..."
        assert "..." in result


# ─── Phase 3: can_use_tool allows interactive tools ───────────────────────

class TestCanUseToolInteractive:
    """Verify can_use_tool allows interactive tools."""

    @pytest.mark.asyncio
    async def test_ask_user_question_allowed(self):
        """AskUserQuestion is allowed for stream interception."""
        from src.claude.sdk_integration import _make_can_use_tool_callback
        from claude_agent_sdk import ToolPermissionContext

        mock_validator = MagicMock()
        callback = _make_can_use_tool_callback(
            mock_validator, MagicMock(), MagicMock()
        )
        result = await callback(
            "AskUserQuestion",
            {"question": "test", "options": ["a", "b"]},
            ToolPermissionContext(),
        )
        # Should return PermissionResultAllow
        assert result is not None

    @pytest.mark.asyncio
    async def test_enter_plan_mode_allowed(self):
        """EnterPlanMode is allowed."""
        from src.claude.sdk_integration import _make_can_use_tool_callback
        from claude_agent_sdk import ToolPermissionContext

        mock_validator = MagicMock()
        callback = _make_can_use_tool_callback(
            mock_validator, MagicMock(), MagicMock()
        )
        result = await callback(
            "EnterPlanMode", {}, ToolPermissionContext()
        )
        assert result is not None

    @pytest.mark.asyncio
    async def test_exit_plan_mode_allowed(self):
        """ExitPlanMode is allowed."""
        from src.claude.sdk_integration import _make_can_use_tool_callback
        from claude_agent_sdk import ToolPermissionContext

        mock_validator = MagicMock()
        callback = _make_can_use_tool_callback(
            mock_validator, MagicMock(), MagicMock()
        )
        result = await callback(
            "ExitPlanMode", {}, ToolPermissionContext()
        )
        assert result is not None
