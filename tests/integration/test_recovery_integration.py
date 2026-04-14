"""Integration tests for the RecoveryManager end-to-end flow.

Uses real SQLite (temp file, auto-cleaned), real repositories, and directly
invokes RecoveryManager._handle_task_failed. Covers full recovery flow, all
5 adversarial scenarios, and recovery logging.
"""

import asyncio
import os
import tempfile
from datetime import UTC, datetime, timedelta
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.boss.persistent_queue import PersistentQueue
from src.boss.recovery import RecoveryManager
from src.config.agent_profile import AgentRegistry
from src.events.types import TaskFailedEvent
from src.storage.database import DatabaseManager
from src.storage.models import TaskQueueItemModel
from src.storage.repositories import TaskQueueRepository, TaskStatusRepository


# ─── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
async def test_env():
    """Create full test environment with real SQLite temp file."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name

    try:
        db = DatabaseManager(db_path)
        await db.initialize()
        task_queue_repo = TaskQueueRepository(db)
        task_status_repo = TaskStatusRepository(db)
        pq = PersistentQueue(task_queue_repo, bot_id="boss")
        await pq.initialize()
        agent_registry = MagicMock(spec=AgentRegistry)
        agent_registry.get_workers = MagicMock(return_value={
            "coder": MagicMock(role="worker"),
        })
        agent_registry.get = MagicMock(return_value=None)
        mock_dispatcher = MagicMock()

        yield RecoveryTestEnv(
            db=db,
            db_path=db_path,
            task_queue_repo=task_queue_repo,
            task_status_repo=task_status_repo,
            pq=pq,
            agent_registry=agent_registry,
            mock_dispatcher=mock_dispatcher,
        )
    finally:
        # Close connection pool on Windows before unlinking
        if db._connection_pool:
            for conn in db._connection_pool:
                try:
                    await conn.close()
                except Exception:
                    pass
            db._connection_pool.clear()
        if os.path.exists(db_path):
            try:
                os.unlink(db_path)
            except PermissionError:
                pass  # Windows may still hold the handle


class RecoveryTestEnv:
    """Container for test dependencies."""

    def __init__(
        self,
        db: DatabaseManager,
        db_path: str,
        task_queue_repo: TaskQueueRepository,
        task_status_repo: TaskStatusRepository,
        pq: PersistentQueue,
        agent_registry: MagicMock,
        mock_dispatcher: MagicMock,
    ) -> None:
        self.db = db
        self.db_path = db_path
        self.task_queue_repo = task_queue_repo
        self.task_status_repo = task_status_repo
        self.pq = pq
        self.agent_registry = agent_registry
        self.mock_dispatcher = mock_dispatcher

    def make_recovery(
        self,
        backoff_base: float = 0.1,
        session_expiry_hours: float = 0.0003,
    ) -> RecoveryManager:
        """Build RecoveryManager with short backoff for fast tests."""
        return RecoveryManager(
            event_bus=MagicMock(),
            task_queue_repo=self.task_queue_repo,
            persistent_queue=self.pq,
            agent_registry=self.agent_registry,
            task_dispatcher=self.mock_dispatcher,
            task_status_repo=self.task_status_repo,
            bot_id="boss",
            max_retries=3,
            backoff_base=backoff_base,
            backoff_multiplier=3.0,
            session_expiry_hours=session_expiry_hours,
        )


# ─── Helpers ─────────────────────────────────────────────────────────────


def _make_task_model(
    task_id: str,
    status: str = "pending",
    retry_count: int = 0,
    session_id: str = None,
    metadata: Dict[str, Any] = None,
    **kwargs,
) -> TaskQueueItemModel:
    """Build a TaskQueueItemModel."""
    return TaskQueueItemModel(
        id=task_id,
        bot_id="boss",
        task_type=kwargs.get("task_type", "code"),
        description=kwargs.get("description", "Fix bug"),
        skill_required=kwargs.get("skill_required", "python"),
        priority=kwargs.get("priority", 1),
        status=status,
        worker_bot_id=kwargs.get("worker_bot_id", "coder"),
        callback_chat_id=kwargs.get("callback_chat_id", "12345"),
        timeout_seconds=kwargs.get("timeout_seconds", 3600),
        retry_count=retry_count,
        session_id=session_id,
        metadata=metadata,
        source=kwargs.get("source", "telegram"),
    )


# ─── Full Recovery Flow ─────────────────────────────────────────────────


class TestFullRecoveryFlow:
    """End-to-end recovery flow tests with real SQLite."""

    @pytest.mark.asyncio
    async def test_checkpoint_resume_recovery(self, test_env):
        """TaskFailedEvent triggers recovery with checkpoint resume strategy."""
        mgr = test_env.make_recovery()
        task_id = "task_checkpoint_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, session_id="sess_valid", metadata={"turn_count": 5},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="worker crash",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is not None, "Retry task should be enqueued"
        assert retry_task.metadata.get("recovery_attempt") == 1
        assert retry_task.metadata.get("original_task_id") == task_id
        assert retry_task.metadata.get("force_new") is False
        assert retry_task.metadata.get("session_id") == "sess_valid"

    @pytest.mark.asyncio
    async def test_fallback_redispatch_recovery(self, test_env):
        """TaskFailedEvent triggers fallback when no checkpoint exists."""
        mgr = test_env.make_recovery()
        task_id = "task_fallback_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, session_id=None, metadata={},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="no session",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is not None
        assert retry_task.metadata.get("force_new") is True
        assert retry_task.metadata.get("session_id") is None


class TestMaxRetriesExhausted:
    """Max retries exhausted - permanently_failed."""

    @pytest.mark.asyncio
    async def test_max_retries_aborts(self, test_env):
        """When retry_count >= max_retries, no retry is dispatched."""
        mgr = test_env.make_recovery()
        task_id = "task_maxretry_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, retry_count=3, session_id=None, metadata={},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="too many failures",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt4", "boss"
        )
        assert retry_task is None


class TestRaceConditionPrevention:
    """Adversarial: TaskCompletedEvent + TaskFailedEvent race."""

    @pytest.mark.asyncio
    async def test_recovery_aborted_when_task_completed(self, test_env):
        """If task completed after failure event, recovery silently aborts."""
        mgr = test_env.make_recovery()
        task_id = "task_race_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(task_id))
        # Manually set status to completed to simulate race
        async with test_env.db.get_connection() as conn:
            await conn.execute(
                "UPDATE task_queue_items SET status = ? WHERE id = ? AND bot_id = ?",
                ("completed", task_id, "boss"),
            )
            await conn.commit()

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="late failure",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is None

        history = await test_env.task_status_repo.get_by_task_id(task_id, bot_id="boss")
        race_entries = [
            h for h in history
            if h.phase.startswith("recovery_attempt_") and h.tool_name == "none"
        ]
        assert len(race_entries) > 0, "Race abort should be logged"


class TestAntiSpoofing:
    """Adversarial: unknown worker_bot_id."""

    @pytest.mark.asyncio
    async def test_recovery_aborted_for_unknown_worker(self, test_env):
        """TaskFailedEvent from unknown worker_bot_id is rejected."""
        mgr = test_env.make_recovery()
        task_id = "task_spoof_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(task_id))

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="unknown_malicious_bot",
            error="suspicious error",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is None

        history = await test_env.task_status_repo.get_by_task_id(task_id, bot_id="boss")
        spoofed_entries = [
            h for h in history
            if h.phase.startswith("recovery_attempt_") and h.tool_name == "none"
        ]
        assert len(spoofed_entries) > 0, "Spoofed attempt should be logged"


class TestStaleSessionGuard:
    """Adversarial: stale session_id."""

    @pytest.mark.asyncio
    async def test_stale_session_fallback(self, test_env):
        """session_id exists but last status > expiry -> fallback force_new=True."""
        mgr = test_env.make_recovery(session_expiry_hours=0.0003)
        task_id = "task_stale_session_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, session_id="sess_stale", metadata={"turn_count": 3},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        old_ts = datetime.now(UTC) - timedelta(hours=2)
        async with test_env.db.get_connection() as conn:
            await conn.execute(
                """INSERT INTO task_status_history
                (task_id, worker_bot_id, phase, tool_name, session_id, timestamp, bot_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (task_id, "coder", "executing", "Claude", "sess_stale",
                 old_ts, "boss"),
            )
            await conn.commit()

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="stale session",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is not None
        assert retry_task.metadata.get("force_new") is True

    @pytest.mark.asyncio
    async def test_stale_turn_count_zero_fallback(self, test_env):
        """session_id exists but turn_count == 0 -> fallback force_new=True."""
        mgr = test_env.make_recovery()
        task_id = "task_stale_turncount_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, session_id="sess_zero", metadata={"turn_count": 0},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="zero turns",
        )
        await mgr._handle_task_failed(event)

        retry_task = await test_env.task_queue_repo.get_task(
            f"{task_id}_attempt1", "boss"
        )
        assert retry_task is not None
        assert retry_task.metadata.get("force_new") is True


class TestRecoveryLogging:
    """Verify recovery logging in task_status_history."""

    @pytest.mark.asyncio
    async def test_recovery_attempt_logged_correctly(self, test_env):
        """Recovery attempt recorded with correct phase/tool_name."""
        mgr = test_env.make_recovery()
        task_id = "task_log_test_001"

        await test_env.task_queue_repo.enqueue(_make_task_model(
            task_id, session_id="sess_log", metadata={"turn_count": 2},
        ))
        await test_env.task_queue_repo.mark_dispatched(task_id, "coder", "boss")

        event = TaskFailedEvent(
            task_id=task_id, worker_bot_id="coder", error="log test",
        )
        await mgr._handle_task_failed(event)

        history = await test_env.task_status_repo.get_by_task_id(task_id, bot_id="boss")
        assert len(history) > 0, "Recovery should be logged"

        recovery_entries = [
            h for h in history if h.phase.startswith("recovery_attempt_")
        ]
        assert len(recovery_entries) > 0, "Recovery entry should exist"

        entry = recovery_entries[0]
        assert entry.phase == "recovery_attempt_1"
        assert entry.tool_name in ("checkpoint_resume", "fallback_redispatch")
        assert entry.session_id == "sess_log"


class TestBackoffTiming:
    """Exponential backoff timing."""

    def test_backoff_timing_increases(self):
        """Backoff delay increases with each attempt."""
        mgr = RecoveryManager(
            event_bus=MagicMock(),
            task_queue_repo=MagicMock(),
            persistent_queue=MagicMock(),
            agent_registry=MagicMock(),
            task_dispatcher=MagicMock(),
            task_status_repo=MagicMock(),
            bot_id="boss",
            max_retries=3,
            backoff_base=0.1,
            backoff_multiplier=3.0,
            session_expiry_hours=1.0,
        )

        assert mgr._calculate_backoff(1) == pytest.approx(0.1, abs=0.001)
        assert mgr._calculate_backoff(2) == pytest.approx(0.3, abs=0.001)
        assert mgr._calculate_backoff(3) == pytest.approx(0.9, abs=0.001)
        assert mgr._calculate_backoff(1) < mgr._calculate_backoff(2) < mgr._calculate_backoff(3)


class TestOrphanCleanup:
    """Verify WorkerExecutor cancel_active_task() behavior."""

    @pytest.mark.asyncio
    async def test_cancel_active_task_works(self):
        """cancel_active_task() cancels running asyncio.Task."""
        from src.bot.worker.execution import TaskCancelledError, WorkerExecutor

        claude_integration = MagicMock()
        claude_integration.run_command = AsyncMock(side_effect=asyncio.CancelledError())
        event_bus = MagicMock()
        task_queue_repo = MagicMock()
        task_queue_repo.get_task = AsyncMock(return_value=None)
        task_queue_repo.db = MagicMock()

        # Use a simple class instance to avoid MagicMock auto-creation issues
        class _Storage:
            task_queue = task_queue_repo

        executor = WorkerExecutor(
            claude_integration=claude_integration,
            event_bus=event_bus,
            bot_id="boss",
            approved_directory="/tmp",
            storage=_Storage(),
        )

        task_data = {
            "task_id": "task_orphan_001",
            "type": "code",
            "description": "Test task",
            "skill_required": "python",
            "priority": 1,
            "timeout_seconds": 3600,
            "callback_chat_id": 12345,
            "force_new": True,
            "session_id": None,
            "parent_task_id": None,
        }

        execute_task = asyncio.create_task(
            executor.execute(task_data),
            name="orphan-test",
        )
        await asyncio.sleep(0.1)
        await executor.cancel_active_task("task_orphan_001")

        try:
            await asyncio.wait_for(execute_task, timeout=2.0)
        except (asyncio.CancelledError, TaskCancelledError):
            pass

        assert "task_orphan_001" not in executor._active_execution_tasks
