"""Persistent task queue backed by SQLite with in-memory fast path.

Keeps the same public API as TaskQueue but stores everything in the database
for crash recovery.  Uses a hybrid approach:
  - Writes go to both DB and in-memory PriorityQueue (fast dequeue).
  - On restart, pending tasks are loaded from DB into memory.
  - Dispatched tasks that were in-flight when the process crashed are
    automatically reset to 'pending'.
"""

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Dict, Optional

import structlog

from .task_queue import MAX_QUEUE_SIZE, QueuedTask, TaskPriority

if TYPE_CHECKING:
    from ..storage.models import TaskQueueItemModel
    from ..storage.repositories import TaskQueueRepository

logger = structlog.get_logger()


class PersistentQueue:
    """Drop-in replacement for TaskQueue backed by SQLite."""

    def __init__(
        self,
        repository: "TaskQueueRepository",
        max_size: int = MAX_QUEUE_SIZE,
        bot_id: str = "default",
    ) -> None:
        """Initialize persistent queue.

        Args:
            repository: TaskQueueRepository for DB persistence.
            max_size: Maximum in-memory queue size (DoS mitigation).
            bot_id: Multi-bot isolation key.
        """
        self._repo = repository
        self._bot_id = bot_id
        self._queue: asyncio.PriorityQueue[QueuedTask] = asyncio.PriorityQueue(
            maxsize=max_size
        )
        self._active_tasks: Dict[str, str] = {}
        self._max_size = max_size

    async def initialize(self) -> int:
        """Recover state from database after restart.

        1. Reset all dispatched tasks back to pending (crash recovery).
        2. Load all pending tasks from DB into in-memory queue.

        Returns:
            Number of tasks recovered from crash.
        """
        recovered = await self._repo.reset_all_dispatched_to_pending(self._bot_id)
        if recovered > 0:
            logger.info(
                "Recovered crashed tasks to pending",
                count=recovered,
                bot_id=self._bot_id,
            )

        pending_count = 0
        while True:
            task = await self._repo.dequeue_any(self._bot_id)
            if task is None:
                break
            queued_task = self._model_to_queued(task)
            await self._queue.put(queued_task)
            pending_count += 1

        logger.info(
            "Persistent queue initialized",
            loaded=pending_count,
            recovered=recovered,
            bot_id=self._bot_id,
        )
        return recovered

    async def enqueue(self, task: QueuedTask) -> None:
        """Add task to queue (both DB and in-memory).

        Blocks if in-memory queue is at capacity.
        """
        # Persist to DB first
        from ..storage.models import TaskQueueItemModel

        model = TaskQueueItemModel(
            id=task.task_id,
            bot_id=self._bot_id,
            parent_task_id=task.metadata.get("parent_task_id"),
            subtask_order=task.metadata.get("subtask_order", 0),
            task_type=task.type,
            description=task.description,
            skill_required=task.skill_required,
            priority=int(task.priority),
            status="pending",
            callback_chat_id=str(task.callback_chat_id),
            timeout_seconds=task.timeout_seconds,
            metadata=task.metadata if task.metadata else None,
            source=task.metadata.get("source", "telegram") if task.metadata else "telegram",
        )
        await self._repo.enqueue(model)

        # Also add to in-memory queue
        await self._queue.put(task)

    async def dequeue(self) -> Optional[QueuedTask]:
        """Non-blocking dequeue. Returns None if empty."""
        try:
            task = self._queue.get_nowait()
            return task
        except asyncio.QueueEmpty:
            return None

    async def wait_for_item(self) -> QueuedTask:
        """Blocking wait until a task is available."""
        return await self._queue.get()

    async def mark_active(self, task_id: str) -> None:
        """Mark task as actively being processed."""
        self._active_tasks[task_id] = "active"

    async def mark_complete(self, task_id: str) -> None:
        """Mark task as completed."""
        self._active_tasks[task_id] = "complete"
        await self._repo.mark_completed(task_id, {}, self._bot_id)

    async def mark_completed(self, task_id: str, result: Dict[str, Any]) -> None:
        """Mark task as completed with structured result data.

        Args:
            task_id: The task identifier.
            result: Dict with keys like success, output, error, worker_bot_id.
        """
        self._active_tasks[task_id] = "complete"
        await self._repo.mark_completed(task_id, result, self._bot_id)

    async def mark_failed(self, task_id: str) -> None:
        """Mark task as failed."""
        self._active_tasks[task_id] = "failed"
        await self._repo.mark_failed(task_id, self._bot_id)

    async def mark_dispatched(self, task_id: str, worker_id: str) -> bool:
        """Mark task as dispatched to a specific worker."""
        return await self._repo.mark_dispatched(task_id, worker_id, self._bot_id)

    def get_active_tasks(self) -> Dict[str, str]:
        """Return snapshot of active tasks."""
        return dict(self._active_tasks)

    def active_count(self) -> int:
        """Count of currently active tasks."""
        return sum(1 for s in self._active_tasks.values() if s == "active")

    def size(self) -> int:
        """In-memory queue size."""
        return self._queue.qsize()

    def is_empty(self) -> bool:
        """Whether in-memory queue is empty."""
        return self._queue.empty()

    @staticmethod
    def _model_to_queued(model: "TaskQueueItemModel") -> QueuedTask:
        """Convert TaskQueueItemModel back to QueuedTask for in-memory queue."""
        if model.priority in (0, 1, 2):
            priority = TaskPriority(model.priority)
        else:
            priority = TaskPriority(1)  # NORMAL
        metadata = model.metadata or {}
        callback = int(model.callback_chat_id) if model.callback_chat_id else 0

        return QueuedTask(
            task_id=model.id,
            type=model.task_type,
            description=model.description,
            skill_required=model.skill_required,
            priority=priority,
            timeout_seconds=model.timeout_seconds,
            callback_chat_id=callback,
            created_at=model.created_at or datetime.now(UTC),
            metadata=metadata,
        )
