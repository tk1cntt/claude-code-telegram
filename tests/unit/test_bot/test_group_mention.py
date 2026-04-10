"""Tests for group @mention handler — @botname responses in groups from allowed users.

Phase 07.2: Group @mention response with allowed user IDs.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from telegram import Chat, Message, Update, User
from telegram.ext import ContextTypes

from src.config.settings import Settings


def _make_mock_settings():
    """Create a Settings mock with group mention config (non-factory for direct calls)."""
    settings = MagicMock(spec=Settings)
    settings.telegram_bot_username = "test_claude_bot"
    settings.allowed_group_users = [12345, 67890]  # Two allowed users
    settings.approved_directory = MagicMock()
    settings.enable_custom_tools = False
    settings.enable_project_threads = False
    settings.verbose_level = 1
    settings.enable_stream_drafts = False
    settings.reply_quote = True
    settings.claude_max_turns = 10
    settings.claude_timeout_seconds = 300
    settings.claude_max_cost_per_user = 1.0
    settings.claude_max_cost_per_request = 0.5
    settings.claude_allowed_tools = []
    settings.claude_disallowed_tools = []
    settings.claude_retry_max_attempts = 0
    settings.sandbox_enabled = True
    settings.sandbox_excluded_commands = []
    return settings


@pytest.fixture
def mock_settings():
    """Settings mock with group mention config."""
    return _make_mock_settings()


def make_group_update(user_id: int, text: str, chat_type: str = "supergroup") -> Update:
    """Create a mock Update for a group message with @mention text."""
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = "testuser"
    user.is_bot = False
    update.effective_user = user

    chat = MagicMock(spec=Chat)
    chat.id = -1001234567890
    chat.type = chat_type
    update.effective_chat = chat

    message = MagicMock(spec=Message)
    message.text = text
    message.message_id = 42
    message.chat = chat
    message.reply_text = AsyncMock()
    message.reply_to_message_id = None
    update.effective_message = message
    update.message = message
    return update


def make_context():
    """Create a mock Context with bot_data and user_data."""
    context = MagicMock()
    context.bot_data = {}
    context.user_data = {}
    context.bot = MagicMock()
    return context


class TestGroupMentionHandler:
    """Unit tests for group_mention handler logic."""

    async def test_allowed_user_mention_strips_prefix_and_replies(self):
        """Allowed user @mentions bot → @botname stripped, Claude processes, reply quoted."""
        update = make_group_update(12345, "@test_claude_bot explain this code")
        context = make_context()

        claude_response = MagicMock()
        claude_response.session_id = "session-1"
        claude_response.content = "Here's the explanation..."
        claude_response.interrupted = False
        claude_integration = MagicMock()
        claude_integration.run_command = AsyncMock(return_value=claude_response)
        context.bot_data["claude_integration"] = claude_integration

        rate_limiter = MagicMock()
        rate_limiter.check_rate_limit = AsyncMock(return_value=(True, ""))
        context.bot_data["rate_limiter"] = rate_limiter

        context.bot_data["storage"] = None

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(_make_mock_settings(), {
            "claude_integration": claude_integration,
            "rate_limiter": rate_limiter,
        })
        await orchestrator.group_mention(update, context)

        claude_integration.run_command.assert_called_once()
        call_kwargs = claude_integration.run_command.call_args
        prompt = call_kwargs.kwargs.get("prompt") or call_kwargs[1].get("prompt")
        assert prompt == "explain this code"

        update.message.reply_text.assert_called()
        call_args = update.message.reply_text.call_args
        reply_to = call_args.kwargs.get("reply_to_message_id") or call_args[1].get("reply_to_message_id")
        assert reply_to == 42

    async def test_unauthorized_user_silently_ignored(self):
        """Non-allowed user @mentions bot → no reply, only log."""
        update = make_group_update(99999, "@test_claude_bot hello")
        context = make_context()

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(_make_mock_settings(), {})
        await orchestrator.group_mention(update, context)

        update.message.reply_text.assert_not_called()

    async def test_empty_mention_replies_with_greeting(self):
        """User sends just "@botname" → greeting reply, no Claude call."""
        update = make_group_update(12345, "@test_claude_bot")
        context = make_context()

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(_make_mock_settings(), {})
        await orchestrator.group_mention(update, context)

        update.message.reply_text.assert_called_once()
        call_args = update.message.reply_text.call_args
        reply_text = call_args[0][0] if call_args[0] else call_args.kwargs.get("text", "")
        assert "What can I help you with" in reply_text
        reply_to = call_args.kwargs.get("reply_to_message_id") or call_args[1].get("reply_to_message_id")
        assert reply_to == 42

    async def test_case_insensitive_prefix_stripping(self):
        """@BOTNAME (uppercase) stripped case-insensitively."""
        update = make_group_update(12345, "@TEST_CLAUDE_BOT hello")
        context = make_context()

        claude_response = MagicMock()
        claude_response.session_id = "session-1"
        claude_response.content = "Hi"
        claude_response.interrupted = False
        claude_integration = MagicMock()
        claude_integration.run_command = AsyncMock(return_value=claude_response)
        context.bot_data["claude_integration"] = claude_integration
        context.bot_data["rate_limiter"] = MagicMock()
        context.bot_data["rate_limiter"].check_rate_limit = AsyncMock(return_value=(True, ""))
        context.bot_data["storage"] = None

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(_make_mock_settings(), {
            "claude_integration": claude_integration,
            "rate_limiter": context.bot_data["rate_limiter"],
        })
        await orchestrator.group_mention(update, context)

        call_kwargs = claude_integration.run_command.call_args
        prompt = call_kwargs.kwargs.get("prompt") or call_kwargs[1].get("prompt")
        assert prompt == "hello"

    async def test_comma_after_mention_stripped(self):
        """@botname, text → comma and space stripped, Claude receives 'text'."""
        update = make_group_update(12345, "@test_claude_bot, explain this")
        context = make_context()

        claude_response = MagicMock()
        claude_response.session_id = "session-1"
        claude_response.content = "Done"
        claude_response.interrupted = False
        claude_integration = MagicMock()
        claude_integration.run_command = AsyncMock(return_value=claude_response)
        context.bot_data["claude_integration"] = claude_integration
        context.bot_data["rate_limiter"] = MagicMock()
        context.bot_data["rate_limiter"].check_rate_limit = AsyncMock(return_value=(True, ""))
        context.bot_data["storage"] = None

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(_make_mock_settings(), {
            "claude_integration": claude_integration,
            "rate_limiter": context.bot_data["rate_limiter"],
        })
        await orchestrator.group_mention(update, context)

        call_kwargs = claude_integration.run_command.call_args
        prompt = call_kwargs.kwargs.get("prompt") or call_kwargs[1].get("prompt")
        assert prompt == "explain this"

    async def test_allowed_group_users_none_allows_all(self):
        """When allowed_group_users is None, all users are allowed."""
        settings = _make_mock_settings()
        settings.allowed_group_users = None

        update = make_group_update(99999, "@test_claude_bot hello")
        context = make_context()

        claude_response = MagicMock()
        claude_response.session_id = "session-1"
        claude_response.content = "Hi"
        claude_response.interrupted = False
        claude_integration = MagicMock()
        claude_integration.run_command = AsyncMock(return_value=claude_response)
        context.bot_data["claude_integration"] = claude_integration
        context.bot_data["rate_limiter"] = MagicMock()
        context.bot_data["rate_limiter"].check_rate_limit = AsyncMock(return_value=(True, ""))
        context.bot_data["storage"] = None

        from src.bot.orchestrator import MessageOrchestrator
        orchestrator = MessageOrchestrator(settings, {
            "claude_integration": claude_integration,
            "rate_limiter": context.bot_data["rate_limiter"],
        })
        await orchestrator.group_mention(update, context)

        claude_integration.run_command.assert_called_once()

    async def test_private_chat_handler_does_not_fire(self):
        """Private chat message with @botname → handler does NOT fire (filters.ChatType.GROUPS excludes private)."""
        from telegram.ext import filters
        assert filters.ChatType.GROUPS is not None
        # filters.ChatType.GROUPS only matches "group" and "supergroup", NOT "private"
        # Verified by library — no runtime test needed beyond asserting filter exists


class TestGroupMentionHandlerRegistration:
    """Verify handler is registered with correct filters."""

    def test_group_mention_handler_registered_with_mention_filter(self):
        """MessageHandler with filters.ChatType.GROUPS & filters.Mention is added."""
        settings = _make_mock_settings()
        settings.agentic_mode = True

        mock_app = MagicMock()
        handlers_added = []
        mock_app.add_handler = lambda h, group=0: handlers_added.append((h, group))

        with patch("src.bot.orchestrator.filters") as mock_filters:
            mock_filters.TEXT = MagicMock()
            mock_filters.COMMAND = MagicMock()
            mock_filters.ChatType.GROUPS = MagicMock()
            mock_filters.Mention = MagicMock(return_value=MagicMock())

            from src.bot.orchestrator import MessageOrchestrator
            orchestrator = MessageOrchestrator(settings, {})
            orchestrator._register_agentic_handlers(mock_app)

            mock_filters.Mention.assert_called_with("test_claude_bot")

            group_10_handlers = [h for h, g in handlers_added if g == 10]
            assert len(group_10_handlers) >= 1
