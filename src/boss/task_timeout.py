"""Task timeout manager — enforces hard timeouts on dispatched tasks.

Each task has a configurable timeout (from agent profile).
When timeout expires, the task is marked as failed.
No retry — retry is Phase 4.
"""

import asyncio
from typing import Any, Callable, Coroutine, Dict, Optional

import structlog

logger = structlog.get_logger()


class TaskTimeoutManager:
    """Manages per-task hard timeouts."""

    def __init__(
        self,
        task_queue: Any,  # TaskQueue — avoid circular import
        on_timeout: Optional[Callable[[str], Coroutine[Any, Any, None]]] = None,
    ) -> None:
        self._task_queue = task_queue
        self._on_timeout = on_timeout or self._default_on_timeout
        self._timers: Dict[str, asyncio.Task] = {}

    async def _default_on_timeout(self, task_id: str) -> None:
        """Default timeout handler — mark task as failed."""
        self._task_queue.mark_failed(task_id)
        logger.warning("Task timed out", task_id=task_id)

    def start_timeout(self, task_id: str, timeout_seconds: int) -> None:
        """Start a hard timeout for a task.

        If a timer already exists for this task_id, it is cancelled first.
        """
        # Cancel existing timer if any (idempotent)
        if task_id in self._timers:
            self.cancel_timeout(task_id)

        timer = asyncio.create_task(
            self._timeout_timer(task_id, timeout_seconds),
            name=f"timeout-{task_id}",
        )
        self._timers[task_id] = timer
        logger.info(
            "Task timeout started",
            task_id=task_id,
            timeout_seconds=timeout_seconds,
        )

    def cancel_timeout(self, task_id: str) -> None:
        """Cancel the timeout for a task. Safe to call if timer doesn't exist."""
        timer = self._timers.pop(task_id, None)
        if timer is not None:
            timer.cancel()
            logger.debug("Task timeout cancelled", task_id=task_id)

    async def _timeout_timer(self, task_id: str, timeout_seconds: int) -> None:
        """Internal timer — sleeps then calls timeout callback."""
        try:
            await asyncio.sleep(timeout_seconds)
            await self._on_timeout(task_id)
        except asyncio.CancelledError:
            # Expected when task completes before timeout
            pass

    def cancel_all(self) -> None:
        """Cancel all running timeouts. Used during clean shutdown."""
        for task_id in list(self._timers.keys()):
            self.cancel_timeout(task_id)
        logger.info("All task timeouts cancelled", count=len(self._timers))
