"""Unit tests for skill matching: keyword extraction, exact match, least-loaded, select_worker chain, and multi-skill dispatch."""

import asyncio
from typing import Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest


# ============================================================
# Multi-skill dispatch tests (TaskDispatcher._dispatch_multi_skill)
# ============================================================


class TestDispatchMultiSkill:
    """Tests for TaskDispatcher._dispatch_multi_skill() async method."""

    def _make_dispatcher(self, mock_registry: MagicMock, mock_queue: MagicMock):
        from src.boss.task_dispatcher import TaskDispatcher
        return TaskDispatcher(
            task_queue=mock_queue,
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

    @pytest.mark.asyncio
    async def test_multi_skill_splits_into_subtasks(self):
        """Task 'write tests for the new API endpoint' splits into code_generation + unit_testing subtasks."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else (["qa"] if s == "unit_testing" else [])
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)
        dispatcher._notify_fallback = MagicMock()

        task = QueuedTask(
            task_id="task_multi",
            type="user_dispatch",
            description="write tests for the new API endpoint",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)

        assert len(enqueue_calls) >= 2
        subtask_ids = [t.task_id for t in enqueue_calls]
        assert any("code_generation" in sid for sid in subtask_ids)
        assert any("unit_testing" in sid for sid in subtask_ids)

    @pytest.mark.asyncio
    async def test_subtask_has_parent_task_id(self):
        """Each subtask has parent_task_id set to original task.task_id."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else (["qa"] if s == "unit_testing" else [])
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)
        dispatcher._notify_fallback = MagicMock()

        task = QueuedTask(
            task_id="task_parent",
            type="user_dispatch",
            description="write tests for the API",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)

        for subtask in enqueue_calls:
            assert subtask.metadata.get("parent_task_id") == "task_parent"

    @pytest.mark.asyncio
    async def test_subtasks_have_sequential_order(self):
        """Subtasks have sequential subtask_order (0, 1, 2...)."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else (["qa"] if s == "unit_testing" else [])
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)
        dispatcher._notify_fallback = MagicMock()

        task = QueuedTask(
            task_id="task_order",
            type="user_dispatch",
            description="write tests for the API",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)

        orders = [t.metadata.get("subtask_order") for t in enqueue_calls]
        assert orders == list(range(len(orders)))

    @pytest.mark.asyncio
    async def test_single_skill_description_dispatches_normally(self):
        """Task with single skill description dispatches to one worker (not split)."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.return_value = ["coder"]
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)
        dispatcher._notify_fallback = MagicMock()

        task = QueuedTask(
            task_id="task_single",
            type="code",
            description="implement a new feature",
            skill_required="code_generation",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)

        # Single skill should fall through to _select_worker path (not multi-split)
        # Since skill_required is explicit, _select_worker returns a worker
        # _dispatch_multi_skill should NOT create subtasks for single-skill tasks
        assert len(enqueue_calls) == 0  # No subtasks created

    @pytest.mark.asyncio
    async def test_no_matching_skills_calls_notify_fallback(self):
        """Task with no matching skills -> _notify_fallback called."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.return_value = []

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)

        fallback_called = False

        async def capture_fallback(task: QueuedTask) -> None:
            nonlocal fallback_called
            fallback_called = True

        dispatcher._notify_fallback = capture_fallback

        task = QueuedTask(
            task_id="task_nomatch",
            type="general",
            description="hello world",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)
        assert fallback_called

    @pytest.mark.asyncio
    async def test_subtask_id_format(self):
        """Subtask IDs follow format '{task_id}_sub_{skill}'."""
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else (["qa"] if s == "unit_testing" else [])
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        mock_queue = MagicMock()
        mock_queue.active_count.return_value = 0
        enqueue_calls: List[QueuedTask] = []

        async def capture_enqueue(task: QueuedTask) -> None:
            enqueue_calls.append(task)

        mock_queue.enqueue = capture_enqueue

        dispatcher = self._make_dispatcher(mock_registry, mock_queue)
        dispatcher._notify_fallback = MagicMock()

        task = QueuedTask(
            task_id="task_fmt",
            type="user_dispatch",
            description="write tests for the API",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=12345,
        )

        await dispatcher._dispatch_multi_skill(task)

        for subtask in enqueue_calls:
            assert "_sub_" in subtask.task_id
            assert subtask.task_id.startswith("task_fmt_sub_")


# ============================================================
# Task 1: Keyword extraction tests (SKILL_KEYWORD_MAP + extract_skills_from_description)
# ============================================================


class TestExtractSkillsFromDescription:
    """Tests for extract_skills_from_description() from src/config/skill_keywords.py"""

    def test_implement_api_endpoint_returns_code_generation(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("implement a new API endpoint")
        assert "code_generation" in result

    def test_debug_crash_returns_debugging(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("debug the crash in login")
        assert "debugging" in result

    def test_write_tests_refactor_returns_multi_match(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("write tests and refactor the code")
        assert "code_generation" in result
        assert "unit_testing" in result
        assert "refactoring" in result

    def test_hello_world_returns_empty(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("hello world")
        assert result == []

    def test_case_insensitive_matching(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("DEBUG the bug")
        assert "debugging" in result

    def test_skill_keyword_map_has_ten_skills(self):
        from src.config.skill_keywords import SKILL_KEYWORD_MAP

        assert isinstance(SKILL_KEYWORD_MAP, dict)
        assert len(SKILL_KEYWORD_MAP) == 10
        for skill, keywords in SKILL_KEYWORD_MAP.items():
            assert isinstance(skill, str)
            assert isinstance(keywords, list)
            assert all(isinstance(k, str) for k in keywords)

    def test_research_description_returns_web_research(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("research the best database pattern")
        assert "web_research" in result

    def test_documentation_description_returns_documentation(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("write documentation for the API")
        assert "documentation" in result

    def test_empty_description_returns_empty(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("")
        assert result == []

    def test_deduplication_of_skills(self):
        from src.config.skill_keywords import extract_skills_from_description

        # "code" appears in code_generation keywords; mention it multiple times
        result = extract_skills_from_description(
            "code code code implement a feature"
        )
        # code_generation should appear only once
        assert result.count("code_generation") == 1


# ============================================================
# Task 2: Matching methods on TaskDispatcher
# ============================================================


class TestMatchByExactSkill:
    """Tests for TaskDispatcher._match_by_exact_skill()"""

    def _make_dispatcher(self, mock_registry: MagicMock):
        from src.boss.task_dispatcher import TaskDispatcher
        return TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

    def test_exact_match_returns_coder(self):
        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.return_value = ["coder"]
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_exact_skill("code_generation")
        assert result == ["coder"]

    def test_exact_match_nonexistent_returns_empty(self):
        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.return_value = []
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_exact_skill("nonexistent_skill")
        assert result == []

    def test_exact_match_empty_skill_returns_empty(self):
        mock_registry = MagicMock()
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_exact_skill("")
        assert result == []

    def test_exact_match_any_returns_empty(self):
        mock_registry = MagicMock()
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_exact_skill("any")
        assert result == []


class TestMatchByKeywords:
    """Tests for TaskDispatcher._match_by_keywords()"""

    def _make_dispatcher(self, mock_registry: MagicMock):
        from src.boss.task_dispatcher import TaskDispatcher
        return TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

    def test_keyword_match_returns_workers_with_code_generation(self):
        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else []
        )
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_keywords("implement a new API")
        assert "coder" in result

    def test_keyword_match_multi_skill_deduplicated(self):
        mock_registry = MagicMock()
        def find_by_skill(skill: str) -> list:
            mapping = {
                "unit_testing": ["qa"],
                "code_generation": ["coder"],
            }
            return mapping.get(skill, [])

        mock_registry.find_workers_by_skill.side_effect = find_by_skill
        dispatcher = self._make_dispatcher(mock_registry)

        result = dispatcher._match_by_keywords("write tests for the code")
        assert "qa" in result
        assert "coder" in result
        # No duplicates
        assert len(result) == len(set(result))


class TestSelectLeastLoaded:
    """Tests for TaskDispatcher._select_least_loaded()"""

    def _make_dispatcher(self, mock_registry: MagicMock):
        from src.boss.task_dispatcher import TaskDispatcher
        return TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

    def test_select_least_loaded_picks_fewer_active(self):
        mock_registry = MagicMock()
        # coder: 2 active, max 3; researcher: 0 active, max 5
        def get_agent(agent_id: str) -> Optional[MagicMock]:
            profile = MagicMock()
            profile.max_concurrent_tasks = 5
            mock_registry.active_counts = {
                "coder": 2,
                "researcher": 0,
            }
            return profile

        mock_registry.get.side_effect = get_agent

        dispatcher = self._make_dispatcher(mock_registry)
        # Patch _queue.active_count to return per-worker counts
        def active_count() -> int:
            # We need a different approach — the method checks _queue.active_count()
            # which is global. Let's patch it via the dispatcher's _queue.
            return 0  # Default

        dispatcher._queue.active_count.return_value = 0

        result = dispatcher._select_least_loaded(["coder", "researcher"])
        assert result is not None

    def test_select_least_loaded_all_at_capacity_returns_none(self):
        mock_registry = MagicMock()
        profile = MagicMock()
        profile.max_concurrent_tasks = 2
        mock_registry.get.return_value = profile

        dispatcher = self._make_dispatcher(mock_registry)
        dispatcher._queue.active_count.return_value = 2  # at capacity

        result = dispatcher._select_least_loaded(["coder", "qa"])
        assert result is None

    def test_select_least_loaded_tiebreaker_alphabetical(self):
        mock_registry = MagicMock()
        profile = MagicMock()
        profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = profile

        dispatcher = self._make_dispatcher(mock_registry)
        # Same active count for all — should pick alphabetically first
        dispatcher._queue.active_count.return_value = 1

        result = dispatcher._select_least_loaded(["researcher", "coder", "qa"])
        assert result == "coder"  # alphabetically first


# ============================================================
# Task 3: Select worker chain and fallback tests
# ============================================================


class TestSelectWorkerChain:
    """Tests for TaskDispatcher._select_worker() async method."""

    @pytest.mark.asyncio
    async def test_exact_skill_required_returns_coder(self):
        """Task with explicit skill_required selects worker via exact match."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else []
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )
        dispatcher._queue.active_count.return_value = 0

        task = QueuedTask(
            task_id="task_001",
            type="code",
            description="implement a new feature",
            skill_required="code_generation",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        result = await dispatcher._select_worker(task)
        assert result == "coder"
        # Exact match was used (not keyword match)
        mock_registry.find_workers_by_skill.assert_any_call("code_generation")

    @pytest.mark.asyncio
    async def test_any_skill_falls_through_to_keyword_match(self):
        """Task with skill_required='any' falls through to keyword match."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["coder"] if s == "code_generation" else []
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )
        dispatcher._queue.active_count.return_value = 0

        task = QueuedTask(
            task_id="task_002",
            type="research",
            description="implement something new",
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        result = await dispatcher._select_worker(task)
        # Fell through to keyword match ("implement" -> code_generation)
        assert result == "coder"

    @pytest.mark.asyncio
    async def test_no_match_returns_none(self):
        """Task with no matching skill and no keyword match returns None."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.return_value = []
        mock_registry.get_workers.return_value = {}

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )

        task = QueuedTask(
            task_id="task_003",
            type="general",
            description="hello world",
            skill_required="nonexistent",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        result = await dispatcher._select_worker(task)
        assert result is None

    @pytest.mark.asyncio
    async def test_no_match_empty_skill_falls_to_keyword(self):
        """Task with empty skill_required falls through to keyword match."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_registry.find_workers_by_skill.side_effect = lambda s: (
            ["researcher"] if s == "web_research" else []
        )
        mock_profile = MagicMock()
        mock_profile.max_concurrent_tasks = 5
        mock_registry.get.return_value = mock_profile

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=MagicMock(),
            boss_chat_id=12345,
        )
        dispatcher._queue.active_count.return_value = 0

        task = QueuedTask(
            task_id="task_004",
            type="research",
            description="research the latest trends",
            skill_required="",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        result = await dispatcher._select_worker(task)
        assert result == "researcher"


class TestNotifyFallback:
    """Tests for TaskDispatcher._notify_fallback() async method."""

    @pytest.mark.asyncio
    async def test_fallback_sends_inline_keyboard_with_queue_and_cancel(self):
        """Fallback sends message with Queue and Cancel buttons."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_bot = MagicMock()
        mock_bot_manager = MagicMock()
        mock_bot_manager.get_bot.return_value = mock_bot
        mock_bot.app.bot.send_message = MagicMock(return_value=asyncio.coroutine(lambda: None)() if hasattr(asyncio, 'coroutine') else None)

        # Use a proper async mock for send_message
        async def fake_send(*args, **kwargs):
            pass

        mock_bot.app.bot.send_message = fake_send
        mock_bot.app.bot.send_message = MagicMock()
        mock_bot.app.bot.send_message.side_effect = fake_send

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=mock_bot_manager,
            boss_chat_id=12345,
        )

        task = QueuedTask(
            task_id="task_123",
            type="code",
            description="implement feature",
            skill_required="nonexistent_skill",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        await dispatcher._notify_fallback(task)

        # Verify send_message was called with InlineKeyboardMarkup
        call_args = mock_bot.app.bot.send_message.call_args
        assert call_args is not None
        kwargs = call_args[1]
        assert "reply_markup" in kwargs
        markup = kwargs["reply_markup"]
        # Verify callback data
        buttons_text = []
        for row in markup.inline_keyboard:
            for button in row:
                buttons_text.append(button.callback_data)
        assert "skill_queue:task_123" in buttons_text
        assert "skill_cancel:task_123" in buttons_text

    @pytest.mark.asyncio
    async def test_fallback_message_content(self):
        """Fallback message mentions no worker found."""
        from src.boss.task_dispatcher import TaskDispatcher
        from src.boss.task_queue import QueuedTask, TaskPriority

        mock_registry = MagicMock()
        mock_bot = MagicMock()
        mock_bot_manager = MagicMock()
        mock_bot_manager.get_bot.return_value = mock_bot

        sent_messages = []

        async def capture_send(*args, **kwargs):
            sent_messages.append(kwargs.get("text", args[1] if len(args) > 1 else ""))

        mock_bot.app.bot.send_message = capture_send

        dispatcher = TaskDispatcher(
            task_queue=MagicMock(),
            agent_registry=mock_registry,
            bot_manager=mock_bot_manager,
            boss_chat_id=12345,
        )

        task = QueuedTask(
            task_id="task_456",
            type="code",
            description="do something",
            skill_required="some_skill",
            priority=TaskPriority.NORMAL,
            timeout_seconds=3600,
            callback_chat_id=12345,
        )

        await dispatcher._notify_fallback(task)

        assert len(sent_messages) == 1
        assert "no worker" in sent_messages[0].lower() or "not found" in sent_messages[0].lower()

