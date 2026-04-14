"""Boss-side task status monitoring.

Subscribes to TaskStatusEvent from workers, validates anti-spoofing,
stores status history, and detects stalled tasks.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Dict, List, Optional

import structlog

from ..events.types import TaskStatusEvent
from ..storage.models import TaskStatusHistoryModel

if TYPE_CHECKING:
    from ..config.agent_profile import AgentRegistry
    from ..events.bus import EventBus
    from ..storage.repositories import TaskStatusRepository
    from .persistent_queue import PersistentQueue

logger = structlog.get_logger()

ANOMALY_THRESHOLD_SECONDS = 120  # 2 minutes without status update = stalled


class BossTaskMonitor:
    """Monitors worker task status via EventBus subscriptions.

    Subscribes to TaskStatusEvent, validates worker identity,
    stores status history, and provides query APIs for Telegram commands.
    """

    def __init__(
        self,
        event_bus: "EventBus",
        task_status_repo: "TaskStatusRepository",
        agent_registry: "AgentRegistry",
        persistent_queue: "PersistentQueue",
        anomaly_threshold_seconds: int = ANOMALY_THRESHOLD_SECONDS,
        bot_id: str = "default",
    ) -> None:
        """Initialize BossTaskMonitor.

        Args:
            event_bus: Shared EventBus for subscriptions.
            task_status_repo: TaskStatusRepository for status persistence.
            agent_registry: AgentRegistry for worker identity validation.
            persistent_queue: PersistentQueue for active task tracking.
            anomaly_threshold_seconds: Seconds before task considered stalled.
            bot_id: Bot identifier for multi-bot isolation.
        """
        self._event_bus = event_bus
        self._repo = task_status_repo
        self._agent_registry = agent_registry
        self._persistent_queue = persistent_queue
        self._threshold = anomaly_threshold_seconds
        self._bot_id = bot_id

    def register(self) -> None:
        """Subscribe to TaskStatusEvent on the event bus."""
        self._event_bus.subscribe(TaskStatusEvent, self._handle_task_status_event)
        logger.info("BossTaskMonitor registered with event bus")

    async def _handle_task_status_event(self, event: TaskStatusEvent) -> None:
        """Process TaskStatusEvent from a worker.

        Validates worker_bot_id against AgentRegistry (anti-spoofing),
        then stores status in task_status_history table.
        """
        # Anti-spoofing: validate worker_bot_id
        workers = self._agent_registry.get_workers()
        if event.worker_bot_id not in workers:
            logger.warning(
                "Status from unknown worker — possible spoofing",
                worker_bot_id=event.worker_bot_id,
                task_id=event.task_id,
            )
            return

        # Validate task_id is in active tasks or recently completed
        active_tasks = self._persistent_queue.get_active_tasks()
        if event.task_id not in active_tasks:
            # Check if it's a recently completed/failed task (race condition)
            task = await self._repo.get_latest(event.task_id, self._bot_id)
            if task is None:
                logger.debug(
                    "Status for unknown task, ignoring",
                    task_id=event.task_id,
                )
                return

        status = TaskStatusHistoryModel(
            task_id=event.task_id,
            worker_bot_id=event.worker_bot_id,
            phase=event.phase,
            tool_name=event.tool_name,
            files_modified=event.files_modified,
            elapsed_seconds=event.elapsed_seconds,
            session_id=event.session_id,
            timestamp=event.timestamp,
            bot_id=self._bot_id,
        )

        await self._repo.insert(status)
        logger.debug(
            "Status stored",
            task_id=event.task_id,
            phase=event.phase,
            tool=event.tool_name,
        )

    async def detect_stalled_tasks(self) -> Dict[str, TaskStatusHistoryModel]:
        """Find tasks that haven't reported status within threshold.

        Returns dict of task_id -> latest status for stalled tasks.
        """
        stalled: Dict[str, TaskStatusHistoryModel] = {}
        now = datetime.now(UTC)

        active_tasks = self._persistent_queue.get_active_tasks()
        if not active_tasks:
            return stalled

        for task_id in active_tasks:
            latest = await self._repo.get_latest(task_id, self._bot_id)
            if latest is None:
                # No status recorded yet — task may have just started
                continue

            age_seconds = (now - latest.timestamp).total_seconds()
            if age_seconds > self._threshold:
                stalled[task_id] = latest
                logger.warning(
                    "Stalled task detected",
                    task_id=task_id,
                    last_status_age=f"{age_seconds:.0f}s",
                    phase=latest.phase,
                    tool=latest.tool_name,
                )

        return stalled

    async def get_task_status(self, task_id: str) -> Optional[TaskStatusHistoryModel]:
        """Get latest status for a specific task."""
        return await self._repo.get_latest(task_id, self._bot_id)

    async def get_recent_tasks_status(
        self, limit: int = 20
    ) -> List[TaskStatusHistoryModel]:
        """Get most recent status entries across all tasks."""
        return await self._repo.get_recent_all(limit=limit, bot_id=self._bot_id)
