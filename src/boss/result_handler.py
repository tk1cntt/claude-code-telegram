"""Boss-side result handler for worker task completions and failures.

Receives TaskCompletedEvent and TaskFailedEvent from the shared EventBus,
validates anti-spoofing, updates the persistent queue, cancels timeouts,
and notifies the user.
"""

from typing import TYPE_CHECKING

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from ..events.types import TaskCompletedEvent, TaskFailedEvent

if TYPE_CHECKING:
    from ..events.bus import EventBus
    from .persistent_queue import PersistentQueue
    from .task_dispatcher import TaskDispatcher

logger = structlog.get_logger()


class ResultHandler:
    """Handles worker result events on the Boss side.

    Subscribes to TaskCompletedEvent and TaskFailedEvent, validates
    task ownership, updates persistent queue, and notifies users.
    """

    def __init__(
        self,
        task_dispatcher: "TaskDispatcher",
        persistent_queue: "PersistentQueue",
        event_bus: "EventBus",
    ) -> None:
        """Initialize ResultHandler.

        Args:
            task_dispatcher: TaskDispatcher for timeout cancellation and user notification.
            persistent_queue: PersistentQueue for mark_completed / mark_failed.
            event_bus: Shared EventBus to subscribe for result events.
        """
        self._task_dispatcher = task_dispatcher
        self._persistent_queue = persistent_queue
        self._event_bus = event_bus

    def register(self) -> None:
        """Subscribe to TaskCompletedEvent and TaskFailedEvent on the event bus."""
        self._event_bus.subscribe(TaskCompletedEvent, self._handle_task_completed)
        self._event_bus.subscribe(TaskFailedEvent, self._handle_task_failed)
        logger.info("ResultHandler registered with event bus")

    async def _handle_task_completed(self, event: TaskCompletedEvent) -> None:
        """Process a TaskCompletedEvent from a worker.

        Validates task_id is in active tasks (anti-spoofing), cancels the
        timeout, marks the task as completed in the persistent queue, and
        notifies the user.

        Args:
            event: TaskCompletedEvent with result data.
        """
        active_tasks = self._persistent_queue.get_active_tasks()
        if event.task_id not in active_tasks:
            logger.warning(
                "Result for unknown task — possible spoofing",
                task_id=event.task_id,
                worker_bot_id=event.worker_bot_id,
            )
            return

        # Cancel timeout for this task
        self._task_dispatcher._timeout_manager.cancel_timeout(event.task_id)

        # Mark as completed in persistent queue
        result = {
            "success": event.success,
            "output": event.output,
            "error": None,
            "worker_bot_id": event.worker_bot_id,
        }
        await self._persistent_queue.mark_completed(event.task_id, result)

        # Notify user
        output_preview = event.output[:200] if event.output else "(no output)"
        await self._task_dispatcher._notify_user(
            f"Task completed by {event.worker_bot_id}: {output_preview}"
        )

        logger.info(
            "Task completed",
            task_id=event.task_id,
            worker_bot_id=event.worker_bot_id,
            success=event.success,
        )

    async def _handle_task_failed(self, event: TaskFailedEvent) -> None:
        """Process a TaskFailedEvent from a worker.

        Validates task_id is in active tasks (anti-spoofing), cancels the
        timeout, marks the task as failed in the persistent queue, and
        notifies the user.

        Args:
            event: TaskFailedEvent with error data.
        """
        active_tasks = self._persistent_queue.get_active_tasks()
        if event.task_id not in active_tasks:
            logger.warning(
                "Failure report for unknown task — possible spoofing",
                task_id=event.task_id,
                worker_bot_id=event.worker_bot_id,
            )
            return

        # Cancel timeout for this task
        self._task_dispatcher._timeout_manager.cancel_timeout(event.task_id)

        # Mark as failed in persistent queue
        await self._persistent_queue.mark_failed(event.task_id)

        # Notify user with inline keyboard for retry/cancel/details
        error_preview = event.error[:200] if event.error else "Unknown error"
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "\U0001f504 Retry",
                    callback_data=f"status_retry:{event.task_id}",
                ),
                InlineKeyboardButton(
                    "\u274c Cancel",
                    callback_data=f"status_cancel:{event.task_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    "\U0001f4cb Details",
                    callback_data=f"status_details:{event.task_id}",
                ),
            ],
        ])

        await self._task_dispatcher._notify_user(
            f"\u274c Task failed ({event.worker_bot_id}): {error_preview}",
            reply_markup=keyboard,
        )

        logger.warning(
            "Task failed",
            task_id=event.task_id,
            worker_bot_id=event.worker_bot_id,
            error=error_preview,
        )
