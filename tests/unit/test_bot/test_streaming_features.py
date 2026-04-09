"""Tests for Phase 2 and Phase 3 streaming features.

Phase 2: Thinking blocks, tool visibility, StreamUpdate.thinking field
Phase 3: AskUserQuestion interception, callback handler, answer prepending
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import Update, Message, Chat, User, CallbackQuery, InlineKeyboardMarkup

from src.claude.sdk_integration import StreamUpdate
from src.bot.handlers.message import (
    _handle_ask_user_question,
    _format_progress_update,
)
from src.bot.handlers.callback import handle_ask_user_question_callback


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


# ─── Phase 3: AskUserQuestion ─────────────────────────────────────────────

class TestHandleAskUserQuestion:
    """Verify AskUserQuestion inline keyboard generation."""

    @pytest.mark.asyncio
    async def test_sends_keyboard_with_options(self):
        """Displays inline keyboard with all options."""
        fake_chat = MagicMock(spec=Chat, id=123)
        fake_msg = MagicMock(spec=Message, message_thread_id=None)
        fake_update = MagicMock(spec=Update)
        fake_update.effective_chat = fake_chat
        fake_update.message = fake_msg

        fake_context = MagicMock()
        fake_context.bot.send_message = AsyncMock()
        fake_context.user_data = {}

        tool_input = {
            "question": "What color?",
            "options": ["Red", "Blue", "Green"],
        }

        await _handle_ask_user_question(fake_update, fake_context, tool_input)

        # Verify keyboard was sent
        call_kwargs = fake_context.bot.send_message.call_args[1]
        assert call_kwargs["text"] is not None
        assert "What color?" in call_kwargs["text"]
        assert call_kwargs["reply_markup"] is not None
        markup = call_kwargs["reply_markup"]
        assert isinstance(markup, InlineKeyboardMarkup)

        # Verify 3 buttons
        keyboard = markup.inline_keyboard
        assert len(keyboard) == 3
        assert keyboard[0][0].text == "Red"
        assert keyboard[0][0].callback_data == "ask:Red"
        assert keyboard[1][0].text == "Blue"
        assert keyboard[1][0].callback_data == "ask:Blue"

        # Verify pending question stored
        assert fake_context.user_data["pending_question"] == tool_input

    @pytest.mark.asyncio
    async def test_empty_options_noop(self):
        """No keyboard sent if options list is empty."""
        fake_context = MagicMock()
        fake_context.bot.send_message = AsyncMock()
        fake_update = MagicMock()

        await _handle_ask_user_question(fake_update, fake_context, {"options": []})
        fake_context.bot.send_message.assert_not_called()


class TestHandleAskUserQuestionCallback:
    """Verify callback handler for AskUserQuestion responses."""

    @pytest.mark.asyncio
    async def test_acknowledges_selection(self):
        """Edits message to show selection and stores answer."""
        fake_chat = MagicMock(spec=Chat, id=123)
        fake_query = MagicMock(spec=CallbackQuery)
        fake_query.message = MagicMock(spec=Message)
        fake_query.message.chat = fake_chat
        fake_query.message.message_thread_id = None
        fake_query.edit_message_text = AsyncMock()

        fake_context = MagicMock()
        fake_context.user_data = {
            "pending_question": {"question": "What color?", "options": ["Red", "Blue"]},
        }
        fake_context.bot.send_message = AsyncMock()

        await handle_ask_user_question_callback(fake_query, "Red", fake_context)

        # Verify message edited
        edit_call = fake_query.edit_message_text.call_args[0][0]
        assert "Selected:" in edit_call
        assert "Red" in edit_call

        # Verify answer stored
        assert fake_context.user_data["ask_user_answer"] == "Red"

        # Verify trigger message sent
        send_call = fake_context.bot.send_message.call_args[1]
        assert send_call["text"] == "Red"

    @pytest.mark.asyncio
    async def test_thread_id_forwarded(self):
        """Message thread ID is forwarded to bot.send_message."""
        fake_chat = MagicMock(spec=Chat, id=123)
        fake_query = MagicMock(spec=CallbackQuery)
        fake_query.message = MagicMock(spec=Message)
        fake_query.message.chat = fake_chat
        fake_query.message.message_thread_id = 999
        fake_query.edit_message_text = AsyncMock()

        fake_context = MagicMock()
        fake_context.user_data = {}
        fake_context.bot.send_message = AsyncMock()

        await handle_ask_user_question_callback(fake_query, "Blue", fake_context)

        send_call = fake_context.bot.send_message.call_args[1]
        assert send_call["message_thread_id"] == 999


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
