"""Unit tests for /dispatch command, /skills command, and callback handlers.

Tests the user-facing skill routing: dispatch command creates tasks with
auto skill matching, skills command shows worker skills with capacity,
and inline keyboard callbacks handle queue/cancel decisions.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import BotCommand, Chat, Update, User


def _make_update_with_chat(text, chat_id=12345, user_id=999):
    """Create a mock Update with a text message in a chat."""
    update = MagicMock(spec=Update)
    update.effective_user = MagicMock(spec=User, id=user_id, first_name="Tester")
    update.effective_chat = MagicMock(spec=Chat, id=chat_id, type="private")
    update.message = MagicMock()
    update.message.text = text
    update.message.reply_text = AsyncMock()
    return update


def _make_context_with_bot_data(bot_data):
    """Create a mock context with bot_data dict."""
    context = MagicMock()
    context.bot_data = bot_data
    context.user_data = {}
    context.args = []
    return context


# ============================================================
# Task 2: /dispatch command tests
# ============================================================


class TestDispatchCommand:
    """Tests for MessageOrchestrator.agentic_dispatch_command()."""

    @pytest.mark.asyncio
    async def test_dispatch_no_args_shows_usage(self):
        """/dispatch with no args -> 'Usage: /dispatch <task description>'."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            update = _make_update_with_chat("/dispatch")
            update.message.text = "/dispatch"
            context = _make_context_with_bot_data({})

            await orchestrator.agentic_dispatch_command(update, context)

            context_args = update.message.reply_text.call_args
            assert context_args is not None
            response_text = context_args[0][0] if context_args[0] else context_args[1].get("text", "")
            assert "Usage:" in response_text
            assert "/dispatch" in response_text

    @pytest.mark.asyncio
    async def test_dispatch_creates_queued_task_and_calls_multi_skill(self):
        """/dispatch 'implement a new API' -> creates QueuedTask, calls _dispatch_multi_skill."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_dispatcher = MagicMock()
            mock_dispatcher._dispatch_multi_skill = AsyncMock()

            update = _make_update_with_chat("/dispatch implement a new API")
            context = _make_context_with_bot_data({
                "task_dispatcher": mock_dispatcher,
            })

            await orchestrator.agentic_dispatch_command(update, context)

            mock_dispatcher._dispatch_multi_skill.assert_called_once()
            dispatched_task = mock_dispatcher._dispatch_multi_skill.call_args[0][0]
            assert dispatched_task.type == "user_dispatch"
            assert dispatched_task.description == "implement a new API"
            assert dispatched_task.skill_required == "any"

    @pytest.mark.asyncio
    async def test_dispatch_shows_dispatching_message(self):
        """/dispatch shows 'Dispatching task: ...' on success."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_dispatcher = MagicMock()
            mock_dispatcher._dispatch_multi_skill = AsyncMock()

            update = _make_update_with_chat("/dispatch do something")
            context = _make_context_with_bot_data({
                "task_dispatcher": mock_dispatcher,
            })

            await orchestrator.agentic_dispatch_command(update, context)

            reply_args = update.message.reply_text.call_args
            assert reply_args is not None
            response_text = reply_args[0][0] if reply_args[0] else reply_args[1].get("text", "")
            assert "Dispatching task:" in response_text


# ============================================================
# Task 2: /skills command tests
# ============================================================


class TestSkillsCommand:
    """Tests for MessageOrchestrator.agentic_skills_command()."""

    @pytest.mark.asyncio
    async def test_skills_shows_worker_skills(self):
        """/skills -> shows all workers with their skills, descriptions, and capacity."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        from src.config.agent_profile import AgentProfile
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_registry = MagicMock()
            mock_registry.get_workers.return_value = {
                "coder": AgentProfile(
                    agent_id="coder",
                    role="worker",
                    description="Viết code, refactor, debug, implement features",
                    skills=["code_generation", "code_review", "debugging", "refactoring"],
                    tools=[],
                    allowed_bots=[],
                    max_concurrent_tasks=2,
                    timeout_seconds=7200,
                    max_retries=2,
                    can_dispatch_to=[],
                    can_receive_from=["boss"],
                ),
                "researcher": AgentProfile(
                    agent_id="researcher",
                    role="worker",
                    description="Nghiên cứu domain, tìm patterns",
                    skills=["web_research", "codebase_analysis", "architecture_review", "documentation"],
                    tools=[],
                    allowed_bots=[],
                    max_concurrent_tasks=3,
                    timeout_seconds=1800,
                    max_retries=2,
                    can_dispatch_to=[],
                    can_receive_from=["boss"],
                ),
                "qa": AgentProfile(
                    agent_id="qa",
                    role="worker",
                    description="Viết test, chạy test, báo cáo coverage",
                    skills=["unit_testing", "integration_testing", "test_coverage", "bug_detection"],
                    tools=[],
                    allowed_bots=[],
                    max_concurrent_tasks=2,
                    timeout_seconds=1800,
                    max_retries=2,
                    can_dispatch_to=[],
                    can_receive_from=["boss"],
                ),
            }

            mock_dispatcher = MagicMock()
            mock_dispatcher._queue = MagicMock()
            mock_dispatcher._queue.active_count.return_value = 0

            update = _make_update_with_chat("/skills")
            context = _make_context_with_bot_data({
                "agent_registry": mock_registry,
                "task_dispatcher": mock_dispatcher,
            })

            await orchestrator.agentic_skills_command(update, context)

            reply_args = update.message.reply_text.call_args
            assert reply_args is not None
            response_text = reply_args[0][0] if reply_args[0] else reply_args[1].get("text", "")
            assert "Available Workers" in response_text
            assert "coder" in response_text
            assert "code_generation" in response_text
            assert "researcher" in response_text
            assert "qa" in response_text
            assert "Max concurrent: 2" in response_text


# ============================================================
# Task 2: Callback handler tests
# ============================================================


class TestCallbackHandling:
    """Tests for skill_queue and skill_cancel callback handling."""

    @pytest.mark.asyncio
    async def test_skill_queue_callback_enqueues_task(self):
        """Callback 'skill_queue:task_123' -> enqueues task, replies with queued message."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_dispatcher = MagicMock()
            mock_dispatcher.handle_skill_queue_callback = AsyncMock(return_value=True)

            mock_query = MagicMock()
            mock_query.data = "skill_queue:task_123"
            mock_query.answer = AsyncMock()
            mock_query.message = MagicMock()
            mock_query.message.edit_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.callback_query = mock_query
            update.effective_user = MagicMock(spec=User, id=999)
            update.effective_chat = MagicMock(spec=Chat, id=12345)

            context = _make_context_with_bot_data({
                "task_dispatcher": mock_dispatcher,
            })

            await orchestrator.skill_callback_handler(update, context)

            mock_dispatcher.handle_skill_queue_callback.assert_called_once_with("task_123")
            mock_query.message.edit_text.assert_called_once()

    @pytest.mark.asyncio
    async def test_skill_cancel_callback_marks_failed(self):
        """Callback 'skill_cancel:task_123' -> marks task failed, replies with cancelled message."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_dispatcher = MagicMock()
            mock_dispatcher.handle_skill_cancel_callback = AsyncMock(return_value=True)

            mock_query = MagicMock()
            mock_query.data = "skill_cancel:task_123"
            mock_query.answer = AsyncMock()
            mock_query.message = MagicMock()
            mock_query.message.edit_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.callback_query = mock_query
            update.effective_user = MagicMock(spec=User, id=999)
            update.effective_chat = MagicMock(spec=Chat, id=12345)

            context = _make_context_with_bot_data({
                "task_dispatcher": mock_dispatcher,
            })

            await orchestrator.skill_callback_handler(update, context)

            mock_dispatcher.handle_skill_cancel_callback.assert_called_once_with("task_123")

    @pytest.mark.asyncio
    async def test_callback_invalid_format_ignored(self):
        """Callback with invalid format -> ignores silently (no crash)."""
        from src.bot.orchestrator import MessageOrchestrator
        from src.config import create_test_config
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = create_test_config(approved_directory=tmp_dir, agentic_mode=True)
            orchestrator = MessageOrchestrator(settings, {})

            mock_query = MagicMock()
            mock_query.data = "invalid_format_no_colon"
            mock_query.answer = AsyncMock()
            mock_query.message = MagicMock()
            mock_query.message.edit_text = AsyncMock()

            update = MagicMock(spec=Update)
            update.callback_query = mock_query
            update.effective_user = MagicMock(spec=User, id=999)
            update.effective_chat = MagicMock(spec=Chat, id=12345)

            context = _make_context_with_bot_data({})

            # Should not raise
            await orchestrator.skill_callback_handler(update, context)


# ============================================================
# Task 3: Callback handling methods on TaskDispatcher
# ============================================================


class TestTaskDispatcherCallbacks:
    """Tests for TaskDispatcher.handle_skill_queue_callback and handle_skill_cancel_callback."""

    @pytest.mark.asyncio
    async def test_queue_callback_valid_task_returns_true(self):
        """handle_skill_queue_callback with valid task_id -> returns True, task re-enqueued."""
        from src.boss.task_dispatcher import TaskDispatcher

        mock_queue = MagicMock()
        mock_queue.get_active_tasks.return_value = {"task_123": "pending"}
        mock_queue.reset_to_pending = AsyncMock(return_value=True)
        mock_queue.active_count.return_value = 0

        dispatcher = TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=MagicMock(),
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

        result = await dispatcher.handle_skill_queue_callback("task_123")
        assert result is True

    @pytest.mark.asyncio
    async def test_queue_callback_invalid_task_returns_false(self):
        """handle_skill_queue_callback with invalid task_id -> returns False."""
        from src.boss.task_dispatcher import TaskDispatcher

        mock_queue = MagicMock()
        mock_queue.get_active_tasks.return_value = {"other_task": "pending"}

        dispatcher = TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=MagicMock(),
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

        result = await dispatcher.handle_skill_queue_callback("nonexistent_task")
        assert result is False

    @pytest.mark.asyncio
    async def test_cancel_callback_valid_task_returns_true(self):
        """handle_skill_cancel_callback with valid task_id -> returns True, task marked failed."""
        from src.boss.task_dispatcher import TaskDispatcher

        mock_queue = MagicMock()
        mock_queue.get_active_tasks.return_value = {"task_123": "pending"}
        mock_queue.mark_failed = AsyncMock()

        dispatcher = TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=MagicMock(),
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

        result = await dispatcher.handle_skill_cancel_callback("task_123")
        assert result is True
        mock_queue.mark_failed.assert_called_once_with("task_123")

    @pytest.mark.asyncio
    async def test_cancel_callback_invalid_task_returns_false(self):
        """handle_skill_cancel_callback with invalid task_id -> returns False."""
        from src.boss.task_dispatcher import TaskDispatcher

        mock_queue = MagicMock()
        mock_queue.get_active_tasks.return_value = {"other_task": "pending"}

        dispatcher = TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=MagicMock(),
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

        result = await dispatcher.handle_skill_cancel_callback("nonexistent_task")
        assert result is False

    @pytest.mark.asyncio
    async def test_notify_fallback_creates_task_in_queue(self):
        """_notify_fallback creates task in queue with fallback_pending=True."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_bot = MagicMock()
        mock_bot_manager = MagicMock()
        mock_bot_manager.get_bot.return_value = mock_bot
        mock_bot.app = MagicMock()

        sent_messages = []
        sent_markups = []

        async def capture_send(*args, **kwargs):
            sent_messages.append(kwargs.get("text", ""))
            sent_markups.append(kwargs.get("reply_markup"))

        mock_bot.app.bot.send_message = capture_send

        mock_queue = MagicMock()
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=mock_registry,
            bot_manager=mock_bot_manager,
            boss_chat_id=12345,
        )

        task = QueuedTask(
            task_id="task_fallback",
            type="code",
            description="implement feature",
            skill_required="nonexistent_skill",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        await dispatcher._notify_fallback(task)

        # Verify task was enqueued
        assert len(enqueue_calls) == 1
        enqueued = enqueue_calls[0]
        assert enqueued.task_id == "task_fallback"
        assert enqueued.metadata.get("fallback_pending") is True

        # Verify inline keyboard was sent
        assert len(sent_markups) == 1
        markup = sent_markups[0]
        buttons_text = []
        for row in markup.inline_keyboard:
            for button in row:
                buttons_text.append(button.callback_data)
        assert "skill_queue:task_fallback" in buttons_text
        assert "skill_cancel:task_fallback" in buttons_text
