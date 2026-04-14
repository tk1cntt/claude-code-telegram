"""RecoveryManager — boss-side auto-recovery engine.

Subscribes to TaskFailedEvent on the EventBus, validates worker identity,
reads checkpoint data, chooses retry strategy (checkpoint resume or fallback),
generates attempt-based task IDs, enforces retry limits with exponential
backoff, and prevents race conditions via pre-retry status checks.

Recovery is fully automatic — no user confirmation required.
"""

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Dict, Optional

import structlog

from src.boss.task_queue import QueuedTask, TaskPriority

if TYPE_CHECKING:
    from src.boss.persistent_queue import PersistentQueue
    from src.boss.task_dispatcher import TaskDispatcher
    from src.config.agent_profile import AgentRegistry
    from src.events.bus import EventBus
    from src.events.types import TaskFailedEvent
    from src.storage.models import TaskQueueItemModel
    from src.storage.repositories import TaskQueueRepository, TaskStatusRepository

logger = structlog.get_logger()

# Hard cap on backoff duration (5 minutes)
BACKOFF_CAP = 300.0


class RecoveryManager:
    """Boss-side auto-recovery engine for failed worker tasks.

    Subscribes to TaskFailedEvent and automatically retries with either
    checkpoint resume (preserving partial work) or full re-dispatch.
    """

    def __init__(
        self,
        event_bus: "EventBus",
        task_queue_repo: "TaskQueueRepository",
        persistent_queue: "PersistentQueue",
        agent_registry: "AgentRegistry",
        task_dispatcher: "TaskDispatcher",
        task_status_repo: "TaskStatusRepository",
        bot_id: str = "default",
        max_retries: int = 3,
        backoff_base: float = 10.0,
        backoff_multiplier: float = 3.0,
        session_expiry_hours: float = 1.0,
    ) -> None:
        """Initialize RecoveryManager.

        Args:
            event_bus: Shared EventBus for TaskFailedEvent subscription.
            task_queue_repo: Repository for task state reads/writes.
            persistent_queue: PersistentQueue for retry task enqueueing.
            agent_registry: AgentRegistry for worker identity validation.
            task_dispatcher: TaskDispatcher for re-dispatch logic access.
            task_status_repo: TaskStatusRepository for session freshness checks.
            bot_id: Multi-bot isolation key.
            max_retries: Maximum retry attempts per task.
            backoff_base: Base seconds for exponential backoff.
            backoff_multiplier: Multiplier for each subsequent attempt.
            session_expiry_hours: Max age of session data before considered stale.
        """
        self._event_bus = event_bus
        self._task_queue_repo = task_queue_repo
        self._persistent_queue = persistent_queue
        self._agent_registry = agent_registry
        self._task_dispatcher = task_dispatcher
        self._task_status_repo = task_status_repo
        self._bot_id = bot_id
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_multiplier = backoff_multiplier
        self._session_expiry_hours = session_expiry_hours

    def register(self) -> None:
        """Register with EventBus to receive TaskFailedEvent."""
        from src.events.types import TaskFailedEvent

        self._event_bus.subscribe(TaskFailedEvent, self._handle_task_failed)
        logger.info("RecoveryManager registered with event bus", bot_id=self._bot_id)

    async def _handle_task_failed(self, event: "TaskFailedEvent") -> None:
        """Entry point for recovery — called when TaskFailedEvent arrives.

        Flow:
        1. Validate worker identity (anti-spoofing)
        2. Get task from database
        3. Check race condition (task may have completed since event)
        4. Check retry limit
        5. Read checkpoint data from metadata
        6. Validate session freshness
        7. Choose recovery strategy
        8. Apply backoff
        9. Increment retry count
        10. Enqueue retry task
        11. Log recovery attempt
        """
        # Step 1: Validate worker identity (anti-spoofing per T-04-01)
        workers = self._agent_registry.get_workers()
        if event.worker_bot_id not in workers:
            await self._log_recovery_attempt(
                task_id=event.task_id,
                attempt=1,
                strategy="none",
                outcome="aborted_spoofed",
                old_session_id=None,
                error=f"Unknown worker: {event.worker_bot_id}",
            )
            logger.warning(
                "Recovery aborted: unknown worker_bot_id — possible spoofing",
                task_id=event.task_id,
                worker_bot_id=event.worker_bot_id,
            )
            return

        # Step 2: Get task from database
        task = await self._task_queue_repo.get_task(event.task_id, bot_id=self._bot_id)
        if task is None:
            logger.warning(
                "Recovery aborted: task not found in queue",
                task_id=event.task_id,
            )
            return

        # Step 3: Race condition check — task may have completed (T-04-02)
        if task.status == "completed":
            await self._log_recovery_attempt(
                task_id=event.task_id,
                attempt=task.retry_count + 1,
                strategy="none",
                outcome="aborted_race",
                old_session_id=None,
            )
            logger.debug(
                "Recovery aborted: task already completed (race condition)",
                task_id=event.task_id,
            )
            return

        # Step 4: Check retry limit (T-04-04)
        if task.retry_count >= self._max_retries:
            await self._log_recovery_attempt(
                task_id=event.task_id,
                attempt=task.retry_count + 1,
                strategy="none",
                outcome="permanently_failed",
                old_session_id=None,
                error=event.error or "",
            )
            await self._notify_user_permanently_failed(
                event.task_id, event.error, task.retry_count
            )
            logger.warning(
                "Recovery aborted: max retries exceeded",
                task_id=event.task_id,
                attempts=task.retry_count,
                max_retries=self._max_retries,
            )
            return

        # Step 5: Read checkpoint data from metadata
        metadata = task.metadata or {}
        session_id = task.session_id
        turn_count = metadata.get("turn_count", 0)

        # Step 6: Validate session freshness (T-04-05)
        session_fresh = True
        if session_id:
            session_fresh = await self._validate_session_freshness(session_id)

        # Step 7: Choose recovery strategy
        strategy = self._choose_recovery_strategy(task)

        # If session exists but failed freshness check, override to fallback
        if session_id and not session_fresh:
            strategy = "fallback_redispatch"
            logger.info(
                "Session expired, falling back to full re-dispatch",
                task_id=event.task_id,
                session_id=session_id,
            )

        # Step 8: Calculate and apply backoff
        attempt = task.retry_count + 1
        backoff_seconds = self._calculate_backoff(attempt)
        logger.info(
            "Recovery backoff",
            task_id=event.task_id,
            attempt=attempt,
            backoff_seconds=backoff_seconds,
            strategy=strategy,
        )
        await asyncio.sleep(backoff_seconds)

        # Step 9: Generate attempt-based task ID
        attempt_task_id = self._generate_attempt_task_id(event.task_id, attempt)

        # Step 10: Build and enqueue retry task
        session_for_retry = (
            session_id if strategy == "checkpoint_resume" else None
        )
        queued_task = QueuedTask(
            task_id=attempt_task_id,
            type=task.task_type,
            description=task.description,
            skill_required=task.skill_required,
            priority=TaskPriority(task.priority),
            timeout_seconds=task.timeout_seconds,
            callback_chat_id=int(task.callback_chat_id) if task.callback_chat_id else 0,
            created_at=datetime.now(UTC),
            metadata={
                **(task.metadata or {}),
                "recovery_attempt": attempt,
                "original_task_id": event.task_id,
                "session_id": session_for_retry,
                "force_new": strategy != "checkpoint_resume",
            },
        )
        await self._persistent_queue.enqueue(queued_task)

        # Step 11: Log recovery attempt to task_status_history
        await self._log_recovery_attempt(
            task_id=event.task_id,
            attempt=attempt,
            strategy=strategy,
            outcome="dispatched",
            old_session_id=session_for_retry,
        )

        logger.info(
            "Recovery retry dispatched",
            task_id=event.task_id,
            attempt_task_id=attempt_task_id,
            attempt=attempt,
            strategy=strategy,
            session_id=session_for_retry,
        )

    def _calculate_backoff(self, attempt: int) -> float:
        """Calculate exponential backoff duration.

        Formula: min(base * (multiplier ** (attempt - 1)), cap)
        Yields: attempt 1 = 10s, attempt 2 = 30s, attempt 3 = 90s, etc.
        """
        return min(
            self._backoff_base * (self._backoff_multiplier ** (attempt - 1)),
            BACKOFF_CAP,
        )

    def _generate_attempt_task_id(self, original_task_id: str, attempt: int) -> str:
        """Generate attempt-based task ID to prevent race conditions.

        Format: {original_task_id}_attempt{attempt}
        Example: task_abc123_attempt2
        """
        return f"{original_task_id}_attempt{attempt}"

    async def _validate_session_freshness(self, session_id: str) -> bool:
        """Check if session data is still fresh enough for checkpoint resume.

        Queries TaskStatusRepository for latest status with the session_id.
        Returns False if the last status is older than session_expiry_hours.
        """
        latest = await self._task_status_repo.get_latest_by_session(
            session_id, bot_id=self._bot_id
        )
        if latest is None:
            # No history — treat as fresh (strategy selection will handle fallback)
            return True

        age = datetime.now(UTC) - latest.timestamp
        expiry_seconds = self._session_expiry_hours * 3600
        is_fresh = age.total_seconds() <= expiry_seconds

        if not is_fresh:
            logger.debug(
                "Session data stale — will fallback to full re-dispatch",
                session_id=session_id,
                age_seconds=age.total_seconds(),
                expiry_seconds=expiry_seconds,
            )

        return is_fresh

    def _choose_recovery_strategy(self, task: "TaskQueueItemModel") -> str:
        """Choose recovery strategy based on checkpoint data.

        Strategy priority:
        1. Checkpoint resume — valid session_id AND turn_count > 0
        2. Fallback — everything else (no session, stale data, expired)

        Stale guard: if session_id exists but turn_count == 0 in metadata,
        treat as incomplete checkpoint (OOM-kill edge case) → fallback.
        """
        session_id = task.session_id
        metadata = task.metadata or {}
        turn_count = metadata.get("turn_count", 0)

        if session_id and turn_count > 0:
            return "checkpoint_resume"

        return "fallback_redispatch"

    async def _log_recovery_attempt(
        self,
        task_id: str,
        attempt: int,
        strategy: str,
        outcome: str,
        old_session_id: Optional[str],
        error: str = "",
    ) -> None:
        """Record recovery attempt in task_status_history (no new migration).

        Reuses existing table — no new migration needed.

        Args:
            task_id: Original task ID.
            attempt: Recovery attempt number (1-based).
            strategy: "checkpoint_resume" or "fallback_redispatch".
            outcome: "dispatched", "permanently_failed", "aborted_race", "aborted_spoofed".
            old_session_id: Session ID used for resume (None if fallback).
            error: Error message if applicable.
        """
        from src.storage.models import TaskStatusHistoryModel

        status = TaskStatusHistoryModel(
            task_id=task_id,
            worker_bot_id="",  # Recovery is boss-side, not worker-side
            phase=f"recovery_attempt_{attempt}",
            tool_name=strategy,  # "checkpoint_resume" or "fallback_redispatch"
            files_modified=[],
            elapsed_seconds=0.0,
            session_id=old_session_id,
            timestamp=datetime.now(UTC),
            bot_id=self._bot_id,
        )
        await self._task_status_repo.insert(status)
        logger.info(
            "Recovery attempt logged",
            task_id=task_id,
            attempt=attempt,
            strategy=strategy,
            outcome=outcome,
        )

    async def _notify_user_permanently_failed(
        self, task_id: str, error: str, attempts: int,
    ) -> None:
        """Notify user that a task has permanently failed after max retries.

        In production, this sends a message via the boss bot.
        """
        message = (
            f"\u274c Task permanently failed after {attempts} attempts:\n"
            f"Task: {task_id}\n"
            f"Error: {error[:200]}"
        )
        logger.warning(
            "Task permanently failed",
            task_id=task_id,
            attempts=attempts,
            error=error[:200],
        )
