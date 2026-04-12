"""In-memory priority task queue for Boss agent.

Purpose: Provide the Boss agent with a task queue that accepts tasks
from users, prioritizes them (high/normal/low), and serves them to the
dispatcher in priority order. Buffering layer between user input and
task dispatch.

Design:
- asyncio.PriorityQueue (not queue.PriorityQueue) for async compatibility
- Lower IntEnum value = higher priority (HIGH=0 dequeued first)
- sort_key=(priority, created_at) ensures FIFO within same priority
- No persistence -- queue lost on restart (acceptable for Phase 1)
- Bounded queue size to prevent memory exhaustion (DoS mitigation)
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Dict, Optional

import structlog

logger = structlog.get_logger()

# Maximum number of tasks in the queue (DoS mitigation)
MAX_QUEUE_SIZE = 100


class TaskPriority(int):
    """Task priority levels for the Boss agent queue.

    Lower number = higher priority. Implemented as int for natural
    ordering in heapq-based queues while avoiding IntEnum pitfalls.
    """

    def __new__(cls, value: int) -> "TaskPriority":
        return int.__new__(cls, value)


TaskPriority.HIGH = TaskPriority(0)
TaskPriority.NORMAL = TaskPriority(1)
TaskPriority.LOW = TaskPriority(2)


@dataclass(order=True)
class QueuedTask:
    """Task in the priority queue.

    Orderable: priority first, then created_at for FIFO within priority.
    The sort_key field is auto-computed and excluded from init.
    """

    sort_key: tuple = field(init=False, repr=False)
    task_id: str = field(compare=False)
    type: str = field(compare=False)
    description: str = field(compare=False)
    skill_required: str = field(compare=False)
    priority: TaskPriority = field(compare=False)
    timeout_seconds: int = field(compare=False)
    callback_chat_id: int = field(compare=False)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC), compare=False)
    metadata: Dict[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        # Validate description length (mitigation for T-01-04 injection)
        if len(self.description) > 4096:
            raise ValueError(
                f"Task description too long: {len(self.description)} chars "
                f"(max 4096)"
            )
        self.sort_key = (self.priority, self.created_at)


class TaskQueue:
    """In-memory priority task queue for Boss agent.

    - Priority levels: high (0), normal (1), low (2)
    - FIFO within same priority
    - No persistence (acceptable for Phase 1)
    - Tracks active tasks by task_id
    - Bounded size to prevent memory exhaustion
    """

    def __init__(self, max_size: int = MAX_QUEUE_SIZE) -> None:
        self._queue: asyncio.PriorityQueue[QueuedTask] = asyncio.PriorityQueue(
            maxsize=max_size
        )
        self._active_tasks: Dict[str, str] = {}  # task_id -> status
        self._max_size = max_size
        logger.info("Task queue initialized", max_size=max_size)

    async def enqueue(self, task: QueuedTask) -> None:
        """Add a task to the priority queue.

        Blocks if queue is at max capacity.
        """
        await self._queue.put(task)
        logger.info(
            "Task enqueued",
            task_id=task.task_id,
            priority=task.priority,
            queue_size=self._queue.qsize(),
        )

    async def dequeue(self) -> Optional[QueuedTask]:
        """Remove and return the highest priority task.

        Returns None if queue is empty (non-blocking).
        """
        try:
            task = self._queue.get_nowait()
            logger.info(
                "Task dequeued",
                task_id=task.task_id,
                priority=task.priority,
                queue_size=self._queue.qsize(),
            )
            return task
        except asyncio.QueueEmpty:
            return None

    async def wait_for_item(self) -> QueuedTask:
        """Block until a task is available, then return it."""
        task = await self._queue.get()
        logger.info(
            "Task dequeued (wait)",
            task_id=task.task_id,
            priority=task.priority,
            queue_size=self._queue.qsize(),
        )
        return task

    def mark_active(self, task_id: str) -> None:
        """Mark a task as active (dispatched to worker)."""
        self._active_tasks[task_id] = "active"

    def mark_complete(self, task_id: str) -> None:
        """Mark a task as completed successfully."""
        self._active_tasks[task_id] = "complete"

    def mark_failed(self, task_id: str) -> None:
        """Mark a task as failed."""
        self._active_tasks[task_id] = "failed"

    def get_active_tasks(self) -> Dict[str, str]:
        """Return a snapshot of all tracked tasks with their status."""
        return dict(self._active_tasks)

    def active_count(self) -> int:
        """Return count of currently active tasks."""
        return sum(1 for s in self._active_tasks.values() if s == "active")

    def size(self) -> int:
        """Return number of tasks waiting in queue."""
        return self._queue.qsize()

    def is_empty(self) -> bool:
        """Return True if no tasks waiting in queue."""
        return self._queue.empty()
