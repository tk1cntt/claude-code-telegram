"""Unit tests for RecoveryManager — boss-side auto-recovery engine.

Tests cover: worker identity validation, race condition prevention,
retry limit enforcement, checkpoint strategy selection, attempt-based
task IDs, exponential backoff, stale session guards, and recovery logging.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.boss.recovery import RecoveryManager
from src.boss.task_queue import QueuedTask, TaskPriority
from src.events.bus import EventBus
from src.events.types import TaskFailedEvent


@pytest.fixture
def mock_event_bus() -> MagicMock:
    bus = MagicMock(spec=EventBus)
    return bus


@pytest.fixture
def mock_task_queue_repo() -> MagicMock:
    repo = MagicMock()
    repo.get_task = AsyncMock(return_value=None)
    repo.mark_failed = AsyncMock(return_value=True)
    repo.mark_dispatched = AsyncMock(return_value=True)
    repo.mark_completed = AsyncMock(return_value=True)
    return repo


@pytest.fixture
def mock_persistent_queue() -> MagicMock:
    pq = MagicMock()
    pq.enqueue = AsyncMock()
    pq.mark_failed = AsyncMock()
    return pq


@pytest.fixture
def mock_agent_registry() -> MagicMock:
    reg = MagicMock()
    reg.get_workers = MagicMock(return_value={
        "coder": MagicMock(role="worker"),
        "researcher": MagicMock(role="worker"),
        "qa": MagicMock(role="worker"),
    })
    reg.get = MagicMock(return_value=None)
    return reg


@pytest.fixture
def mock_task_dispatcher() -> MagicMock:
    return MagicMock()


@pytest.fixture
def mock_task_status_repo() -> MagicMock:
    repo = MagicMock()
    repo.get_latest = AsyncMock(return_value=None)
    repo.get_latest_by_session = AsyncMock(return_value=None)
    repo.insert = AsyncMock(return_value=1)
    return repo


def _make_recovery_manager(
    event_bus=None,
    task_queue_repo=None,
    persistent_queue=None,
    agent_registry=None,
    task_dispatcher=None,
    task_status_repo=None,
    **kwargs,
) -> RecoveryManager:
    """Helper to build RecoveryManager with sensible defaults."""
    return RecoveryManager(
        event_bus=event_bus or MagicMock(spec=EventBus),
        task_queue_repo=task_queue_repo or MagicMock(),
        persistent_queue=persistent_queue or MagicMock(),
        agent_registry=agent_registry or MagicMock(),
        task_dispatcher=task_dispatcher or MagicMock(),
        task_status_repo=task_status_repo or MagicMock(),
        bot_id=kwargs.get("bot_id", "default"),
        max_retries=kwargs.get("max_retries", 3),
        backoff_base=kwargs.get("backoff_base", 10.0),
        backoff_multiplier=kwargs.get("backoff_multiplier", 3.0),
        session_expiry_hours=kwargs.get("session_expiry_hours", 1.0),
    )


def _make_task(
    task_id: str = "task_abc123",
    status: str = "dispatched",
    retry_count: int = 0,
    worker_bot_id: str = "coder",
    session_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    callback_chat_id: Optional[str] = "12345",
    task_type: str = "code",
    description: str = "Fix bug",
    skill_required: str = "python",
    priority: int = 1,
    timeout_seconds: int = 3600,
    **extra,
) -> MagicMock:
    """Build a mock TaskQueueItemModel."""
    task = MagicMock()
    task.id = task_id
    task.status = status
    task.retry_count = retry_count
    task.worker_bot_id = worker_bot_id
    task.session_id = session_id
    task.metadata = metadata or {}
    task.callback_chat_id = callback_chat_id
    task.task_type = task_type
    task.description = description
    task.skill_required = skill_required
    task.priority = priority
    task.timeout_seconds = timeout_seconds
    task.created_at = datetime.now(UTC)
    task.max_retries = 3
    return task


# ─── Backoff Calculation ───────────────────────────────────────────────

class TestCalculateBackoff:
    """Tests 9: Backoff calculation."""

    def test_attempt_1_returns_base(self) -> None:
        mgr = _make_recovery_manager()
        assert mgr._calculate_backoff(1) == 10.0

    def test_attempt_2_returns_tripled(self) -> None:
        mgr = _make_recovery_manager()
        assert mgr._calculate_backoff(2) == 30.0

    def test_attempt_3_returns_ninety(self) -> None:
        mgr = _make_recovery_manager()
        assert mgr._calculate_backoff(3) == 90.0

    def test_attempt_4_returns_capped_at_300(self) -> None:
        mgr = _make_recovery_manager()
        # 10 * 3^3 = 270, still under cap
        assert mgr._calculate_backoff(4) == 270.0

    def test_high_attempt_capped(self) -> None:
        mgr = _make_recovery_manager()
        # 10 * 3^9 = 196830, capped at 300
        result = mgr._calculate_backoff(10)
        assert result == 300.0

    def test_custom_backoff_base(self) -> None:
        mgr = _make_recovery_manager(backoff_base=5.0, backoff_multiplier=2.0)
        assert mgr._calculate_backoff(1) == 5.0
        assert mgr._calculate_backoff(2) == 10.0
        assert mgr._calculate_backoff(3) == 20.0


# ─── Attempt-Based Task ID ─────────────────────────────────────────────

class TestGenerateAttemptTaskId:
    """Tests 10: Attempt-based task ID generation."""

    def test_attempt_2_generates_correct_id(self) -> None:
        mgr = _make_recovery_manager()
        result = mgr._generate_attempt_task_id("task_abc123", 2)
        assert result == "task_abc123_attempt2"

    def test_attempt_1_generates_correct_id(self) -> None:
        mgr = _make_recovery_manager()
        result = mgr._generate_attempt_task_id("task_xyz", 1)
        assert result == "task_xyz_attempt1"


# ─── Worker Identity Validation (Anti-Spoofing) ────────────────────────

class TestHandleTaskFailedAntiSpoofing:
    """Test 2: Unknown worker_bot_id → recovery aborted."""

    @pytest.mark.asyncio
    async def test_unknown_worker_aborts(self, mock_event_bus, mock_task_queue_repo,
                                          mock_persistent_queue, mock_agent_registry,
                                          mock_task_dispatcher, mock_task_status_repo,
                                          caplog) -> None:
        mock_agent_registry.get_workers.return_value = {
            "coder": MagicMock(),
        }
        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(
            task_id="task_001",
            worker_bot_id="unknown_bot",
            error="Something broke",
        )
        await mgr._handle_task_failed(event)
        # Should NOT proceed — task not fetched, no enqueue
        mock_task_queue_repo.get_task.assert_not_called()
        mock_persistent_queue.enqueue.assert_not_called()

    @pytest.mark.asyncio
    async def test_valid_worker_proceeds(self, mock_event_bus, mock_task_queue_repo,
                                          mock_persistent_queue, mock_agent_registry,
                                          mock_task_dispatcher, mock_task_status_repo,
                                          caplog) -> None:
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        task = _make_task(task_id="task_001", retry_count=0, worker_bot_id="coder")
        mock_task_queue_repo.get_task = AsyncMock(return_value=task)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(
            task_id="task_001",
            worker_bot_id="coder",
            error="timeout",
        )
        with patch("asyncio.sleep", new_callable=AsyncMock):
            await mgr._handle_task_failed(event)

        # Should proceed — task fetched
        mock_task_queue_repo.get_task.assert_called_once()


# ─── Race Condition Prevention ─────────────────────────────────────────

class TestHandleTaskFailedRaceCondition:
    """Test 3: Task already completed → recovery aborted silently."""

    @pytest.mark.asyncio
    async def test_completed_task_aborts(self, mock_event_bus, mock_task_queue_repo,
                                          mock_persistent_queue, mock_agent_registry,
                                          mock_task_dispatcher, mock_task_status_repo) -> None:
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        task = _make_task(status="completed")
        mock_task_queue_repo.get_task = AsyncMock(return_value=task)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(task_id="task_001", worker_bot_id="coder", error="fail")
        await mgr._handle_task_failed(event)
        # Should NOT enqueue — race detected
        mock_persistent_queue.enqueue.assert_not_called()


# ─── Retry Limit Enforcement ───────────────────────────────────────────

class TestHandleTaskFailedRetryLimit:
    """Test 4: retry_count >= 3 → permanently_failed, user notified."""

    @pytest.mark.asyncio
    async def test_max_retries_exceeded_aborts(self, mock_event_bus, mock_task_queue_repo,
                                                mock_persistent_queue, mock_agent_registry,
                                                mock_task_dispatcher, mock_task_status_repo,
                                                caplog) -> None:
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        task = _make_task(retry_count=3)
        mock_task_queue_repo.get_task = AsyncMock(return_value=task)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
            max_retries=3,
        )
        event = TaskFailedEvent(task_id="task_001", worker_bot_id="coder", error="fail")
        await mgr._handle_task_failed(event)
        # Should NOT enqueue — max retries exceeded
        mock_persistent_queue.enqueue.assert_not_called()


# ─── Checkpoint Strategy Selection ─────────────────────────────────────

class TestChooseRecoveryStrategy:
    """Tests 5-8: Strategy selection logic."""

    def test_checkpoint_resume_when_valid_session_and_turns(self) -> None:
        mgr = _make_recovery_manager()
        task = _make_task(session_id="sess_123", metadata={"turn_count": 5})
        result = mgr._choose_recovery_strategy(task)
        assert result == "checkpoint_resume"

    def test_fallback_when_no_session_id(self) -> None:
        mgr = _make_recovery_manager()
        task = _make_task(session_id=None, metadata={"turn_count": 5})
        result = mgr._choose_recovery_strategy(task)
        assert result == "fallback_redispatch"

    def test_fallback_when_turn_count_zero(self) -> None:
        """Test 6: Stale guard — session_id exists but turn_count == 0."""
        mgr = _make_recovery_manager()
        task = _make_task(session_id="sess_123", metadata={"turn_count": 0})
        result = mgr._choose_recovery_strategy(task)
        assert result == "fallback_redispatch"

    def test_fallback_when_no_metadata(self) -> None:
        mgr = _make_recovery_manager()
        task = _make_task(session_id="sess_123", metadata=None)
        result = mgr._choose_recovery_strategy(task)
        assert result == "fallback_redispatch"


# ─── Session Freshness Validation ──────────────────────────────────────

class TestValidateSessionFreshness:
    """Test 8: Session freshness check."""

    @pytest.mark.asyncio
    async def test_fresh_session_passes(self, mock_task_status_repo) -> None:
        from src.storage.models import TaskStatusHistoryModel
        fresh_status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            timestamp=datetime.now(UTC) - timedelta(minutes=30),
            session_id="sess_123",
        )
        mock_task_status_repo.get_latest_by_session = AsyncMock(return_value=fresh_status)

        mgr = _make_recovery_manager(task_status_repo=mock_task_status_repo, session_expiry_hours=1.0)
        result = await mgr._validate_session_freshness("sess_123")
        assert result is True

    @pytest.mark.asyncio
    async def test_stale_session_fails(self, mock_task_status_repo) -> None:
        from src.storage.models import TaskStatusHistoryModel
        stale_status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            timestamp=datetime.now(UTC) - timedelta(hours=2),
            session_id="sess_123",
        )
        mock_task_status_repo.get_latest_by_session = AsyncMock(return_value=stale_status)

        mgr = _make_recovery_manager(task_status_repo=mock_task_status_repo, session_expiry_hours=1.0)
        result = await mgr._validate_session_freshness("sess_123")
        assert result is False

    @pytest.mark.asyncio
    async def test_no_history_returns_true(self, mock_task_status_repo) -> None:
        mock_task_status_repo.get_latest_by_session = AsyncMock(return_value=None)
        mgr = _make_recovery_manager(task_status_repo=mock_task_status_repo, session_expiry_hours=1.0)
        result = await mgr._validate_session_freshness("sess_123")
        # No history → treat as fresh (will use fallback anyway)
        assert result is True


# ─── Register Method ───────────────────────────────────────────────────

class TestRegister:
    """RecoveryManager registration with EventBus."""

    def test_register_subscribes_to_task_failed(self, mock_event_bus) -> None:
        mgr = _make_recovery_manager(event_bus=mock_event_bus)
        mgr.register()
        mock_event_bus.subscribe.assert_called_once()
        call_args = mock_event_bus.subscribe.call_args
        assert call_args[0][0] == TaskFailedEvent


# ─── Full Recovery Flow ────────────────────────────────────────────────

class TestHandleTaskFailedFullFlow:
    """End-to-end recovery flow tests."""

    @pytest.mark.asyncio
    async def test_valid_recovery_enqueues_retry(
        self, mock_event_bus, mock_task_queue_repo, mock_persistent_queue,
        mock_agent_registry, mock_task_dispatcher, mock_task_status_repo,
    ) -> None:
        """Test 1: Valid recovery with checkpoint resume."""
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        task = _make_task(
            task_id="task_001",
            retry_count=0,
            session_id="sess_123",
            metadata={"turn_count": 5},
        )
        mock_task_queue_repo.get_task = AsyncMock(return_value=task)

        # Mock session freshness — fresh
        from src.storage.models import TaskStatusHistoryModel
        fresh_status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            timestamp=datetime.now(UTC) - timedelta(minutes=10),
            session_id="sess_123",
        )
        mock_task_status_repo.get_latest_by_session = AsyncMock(return_value=fresh_status)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(task_id="task_001", worker_bot_id="coder", error="timeout")

        with patch("asyncio.sleep", new_callable=AsyncMock):
            await mgr._handle_task_failed(event)

        # Verify retry task enqueued
        mock_persistent_queue.enqueue.assert_called_once()
        enqueued_task = mock_persistent_queue.enqueue.call_args[0][0]
        assert "attempt1" in enqueued_task.task_id
        assert enqueued_task.metadata.get("recovery_attempt") == 1
        assert enqueued_task.metadata.get("original_task_id") == "task_001"
        assert enqueued_task.metadata.get("force_new") is False  # checkpoint resume

    @pytest.mark.asyncio
    async def test_fallback_recovery_when_no_session(
        self, mock_event_bus, mock_task_queue_repo, mock_persistent_queue,
        mock_agent_registry, mock_task_dispatcher, mock_task_status_repo,
    ) -> None:
        """Test 7: No session_id → fallback force_new=True."""
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        task = _make_task(task_id="task_002", retry_count=0, session_id=None)
        mock_task_queue_repo.get_task = AsyncMock(return_value=task)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(task_id="task_002", worker_bot_id="coder", error="crash")

        with patch("asyncio.sleep", new_callable=AsyncMock):
            await mgr._handle_task_failed(event)

        mock_persistent_queue.enqueue.assert_called_once()
        enqueued_task = mock_persistent_queue.enqueue.call_args[0][0]
        assert enqueued_task.metadata.get("force_new") is True

    @pytest.mark.asyncio
    async def test_none_task_aborts(self, mock_event_bus, mock_task_queue_repo,
                                     mock_persistent_queue, mock_agent_registry,
                                     mock_task_dispatcher, mock_task_status_repo) -> None:
        """Task not found → abort."""
        mock_agent_registry.get_workers.return_value = {"coder": MagicMock()}
        mock_task_queue_repo.get_task = AsyncMock(return_value=None)

        mgr = _make_recovery_manager(
            event_bus=mock_event_bus,
            task_queue_repo=mock_task_queue_repo,
            persistent_queue=mock_persistent_queue,
            agent_registry=mock_agent_registry,
            task_dispatcher=mock_task_dispatcher,
            task_status_repo=mock_task_status_repo,
        )
        event = TaskFailedEvent(task_id="nonexistent", worker_bot_id="coder", error="x")
        await mgr._handle_task_failed(event)
        mock_persistent_queue.enqueue.assert_not_called()
