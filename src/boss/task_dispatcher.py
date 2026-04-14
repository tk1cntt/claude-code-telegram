"""Task dispatcher — dispatches tasks to worker bots via Telegram API.

Receives tasks from the task queue, selects appropriate workers based on
skill requirements, and sends task messages via Telegram sendMessage.

Star topology: Boss <-> Worker only. Workers cannot communicate directly.
"""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

import structlog
from telegram import InlineKeyboardMarkup

from src.config.agent_profile import AgentProfile, AgentRegistry
from src.config.skill_keywords import extract_skills_from_description

from .task_queue import QueuedTask, TaskPriority, TaskQueue
from .task_result import TaskResult
from .task_timeout import TaskTimeoutManager

logger = structlog.get_logger()

# Rate limit: max 1 dispatch per second (T-01-09 DoS mitigation)
DISPATCH_INTERVAL_SECONDS = 1.0


class TaskDispatcher:
    """Dispatches tasks from queue to worker bots via Telegram API."""

    def __init__(
        self,
        task_queue: Any,  # TaskQueue or PersistentQueue
        agent_registry: AgentRegistry,
        bot_manager: Any,  # BotManager — avoid circular import
        boss_chat_id: int,
        worker_executors: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._queue = task_queue
        self._registry = agent_registry
        self._bot_manager = bot_manager
        self._boss_chat_id = boss_chat_id
        self._worker_executors = worker_executors or {}
        self._timeout_manager = TaskTimeoutManager(
            task_queue, on_timeout=self.handle_timeout
        )
        self._running = False
        self._dispatch_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start the dispatch loop."""
        self._running = True
        self._dispatch_task = asyncio.create_task(
            self._dispatch_loop(), name="task-dispatcher"
        )
        logger.info("Task dispatcher started")

    async def stop(self) -> None:
        """Stop the dispatch loop and cancel all timeouts."""
        self._running = False
        if self._dispatch_task:
            self._dispatch_task.cancel()
            try:
                await self._dispatch_task
            except asyncio.CancelledError:
                pass
        self._timeout_manager.cancel_all()
        logger.info("Task dispatcher stopped")

    async def _dispatch_loop(self) -> None:
        """Continuously pull tasks from queue and dispatch them."""
        try:
            while self._running:
                task = await self._queue.wait_for_item()
                await self._dispatch_task_to_worker(task)
                # Rate limit dispatches (T-01-09)
                await asyncio.sleep(DISPATCH_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            logger.info("Dispatch loop cancelled")

    async def _dispatch_task_to_worker(self, task: QueuedTask) -> None:
        """Dispatch a single task to an appropriate worker.

        Selection strategy:
        1. Find workers with matching skill
        2. Fallback to any available worker
        3. Check availability (active_count < max_concurrent_tasks)
        4. Check authorization (can_dispatch_to)
        5. Direct dispatch via WorkerExecutor if available, else Telegram sendMessage
        """
        skill = task.skill_required
        worker_ids: List[str] = self._registry.find_workers_by_skill(skill)

        if not worker_ids:
            logger.warning(
                "No workers with exact skill match, falling back to any worker",
                skill=skill,
            )
            worker_ids = list(self._registry.get_workers().keys())

        if not worker_ids:
            await self._notify_user(
                "\u274c No workers available for task."
            )
            self._queue.mark_failed(task.task_id)
            return

        # Try each worker until one accepts
        dispatched = False
        for worker_id in worker_ids:
            profile = self._registry.get(worker_id)
            if profile is None:
                continue

            # Check authorization: Boss must be allowed to dispatch to this worker
            boss_profile = self._registry.get("boss")
            if boss_profile and not boss_profile.can_dispatch(worker_id):
                logger.warning(
                    "Boss not authorized to dispatch to worker",
                    worker_id=worker_id,
                )
                continue

            # Check availability
            active_count = self._queue.active_count()
            if active_count >= profile.max_concurrent_tasks:
                logger.debug(
                    "Worker at capacity, skipping",
                    worker_id=worker_id,
                    active_count=active_count,
                    max_concurrent=profile.max_concurrent_tasks,
                )
                continue

            # Prefer direct dispatch if WorkerExecutor available
            worker_executor = self._bot_manager.get_worker_executor(worker_id)
            if worker_executor is not None:
                success = await self._direct_dispatch(task, worker_id, worker_executor)
            else:
                # Fallback: sendMessage via Telegram
                success = await self._send_task_message(task, worker_id)

            if success:
                self._queue.mark_active(task.task_id)
                # Persist dispatch state if using persistent queue
                if hasattr(self._queue, "mark_dispatched"):
                    await self._queue.mark_dispatched(task.task_id, worker_id)
                self._timeout_manager.start_timeout(
                    task.task_id, task.timeout_seconds
                )
                logger.info(
                    "Task dispatched",
                    task_id=task.task_id,
                    worker_id=worker_id,
                    mode="direct" if worker_executor else "telegram",
                )
                dispatched = True
                break

        if not dispatched:
            await self._notify_user(
                "\u23f3 All workers busy or unavailable."
            )
            # Re-enqueue for later
            await self._queue.enqueue(task)

    async def _direct_dispatch(
        self, task: QueuedTask, worker_id: str, executor: Any
    ) -> bool:
        """Dispatch task directly to WorkerExecutor.execute() (same-process).

        Result comes back via EventBus (TaskCompletedEvent/TaskFailedEvent)
        handled by ResultHandler. No Telegram messaging involved.
        """
        try:
            task_data = {
                "task_id": task.task_id,
                "type": task.type,
                "description": task.description,
                "skill_required": task.skill_required,
                "priority": int(task.priority),
                "timeout_seconds": task.timeout_seconds,
                "callback_chat_id": self._boss_chat_id,
                "parent_task_id": task.metadata.get("parent_task_id"),
                "created_at": task.created_at.isoformat(),
            }

            # Fire-and-forget: execute() publishes result events via EventBus
            # ResultHandler will handle TaskCompletedEvent/TaskFailedEvent
            asyncio.create_task(
                executor.execute(task_data),
                name=f"worker-execute-{task.task_id}",
            )
            return True

        except Exception as e:
            logger.error(
                "Direct dispatch failed",
                task_id=task.task_id,
                worker_id=worker_id,
                error=str(e),
            )
            return False

    async def _send_task_message(self, task: QueuedTask, worker_id: str) -> bool:
        """Send a task message to a worker bot via Telegram API.

        Task message format (JSON string):
        {
            "task_id": "...",
            "type": "...",
            "description": "...",
            "skill_required": "...",
            "priority": "high|normal|low",
            "timeout_seconds": 7200,
            "callback_chat_id": -1001234567890,
            "created_at": "2026-04-10T12:00:00+00:00"
        }

        Phase 1: worker_chat_id must be in task.metadata (Phase 2 adds
        worker registration to populate this automatically).
        """
        try:
            # Get worker bot instance
            worker_bot = self._bot_manager.get_bot(worker_id)
            if worker_bot is None or worker_bot.app is None:
                logger.error("Worker bot not available", worker_id=worker_id)
                return False

            # Get worker chat_id from task metadata (Phase 1 workaround)
            worker_chat_id = task.metadata.get("worker_chat_id")
            if not worker_chat_id:
                logger.error(
                    "No worker_chat_id in task metadata",
                    task_id=task.task_id,
                    worker_id=worker_id,
                )
                return False

            # Build task message
            priority_names = {0: "high", 1: "normal", 2: "low"}
            task_message = {
                "task_id": task.task_id,
                "type": task.type,
                "description": task.description,
                "skill_required": task.skill_required,
                "priority": priority_names.get(int(task.priority), "normal"),
                "timeout_seconds": task.timeout_seconds,
                "callback_chat_id": self._boss_chat_id,
                "created_at": task.created_at.isoformat(),
            }
            message_text = json.dumps(task_message, ensure_ascii=False)

            # Send via worker bot's Telegram app
            await worker_bot.app.bot.send_message(
                chat_id=worker_chat_id,
                text=message_text,
            )
            return True

        except Exception as e:
            logger.error(
                "Failed to send task message",
                task_id=task.task_id,
                worker_id=worker_id,
                error=str(e),
            )
            return False

    async def handle_result(self, result: TaskResult) -> None:
        """Process a result reply from a worker.

        T-01-07: Validates task_id exists in active_tasks before processing.
        """
        # Validate task_id (anti-spoofing)
        active_tasks = self._queue.get_active_tasks()
        if result.task_id not in active_tasks:
            logger.warning(
                "Result for unknown task — possible spoofing",
                task_id=result.task_id,
                worker_id=result.worker_id,
            )
            return

        # Cancel timeout for this task
        self._timeout_manager.cancel_timeout(result.task_id)

        if result.success:
            self._queue.mark_complete(result.task_id)
            await self._notify_user(
                f"\u2705 Task completed by {result.worker_id}:\n{result.output[:200]}"
            )
        else:
            self._queue.mark_failed(result.task_id)
            error_msg = result.error or "Unknown error"
            await self._notify_user(
                f"\u274c Task failed ({result.worker_id}):\n{error_msg[:200]}"
            )

        logger.info(
            "Task result processed",
            task_id=result.task_id,
            worker_id=result.worker_id,
            success=result.success,
        )

    async def handle_timeout(self, task_id: str) -> None:
        """Callback for TaskTimeoutManager when a task times out."""
        self._queue.mark_failed(task_id)
        await self._notify_user(
            f"\u23f0 Task timed out: {task_id}"
        )
        logger.warning("Task timed out", task_id=task_id)

    async def _notify_user(
        self,
        message: str,
        reply_markup: Optional[InlineKeyboardMarkup] = None,
    ) -> None:
        """Send a notification message to the user via the boss bot."""
        try:
            boss_bot = self._bot_manager.get_bot("boss")
            if boss_bot is None or boss_bot.app is None:
                logger.error("Boss bot not available for notification")
                return

            await boss_bot.app.bot.send_message(
                chat_id=self._boss_chat_id,
                text=message,
                reply_markup=reply_markup,
            )
        except Exception as e:
            logger.error("Failed to notify user", error=str(e))

    # --- Skill matching methods (two-tier: exact -> keyword -> least-loaded) ---

    def _match_by_exact_skill(self, skill: str) -> List[str]:
        """Find workers that have the exact skill required.

        First tier of matching per D-01. Returns empty list if skill
        is empty string or "any".

        Args:
            skill: The skill name to match exactly.

        Returns:
            List of worker IDs that have the specified skill.
        """
        if not skill or skill.lower() == "any":
            logger.debug("No exact skill match requested", skill=skill)
            return []

        worker_ids = self._registry.find_workers_by_skill(skill)
        logger.debug(
            "Exact skill match",
            skill=skill,
            worker_count=len(worker_ids),
            workers=worker_ids,
        )
        return worker_ids

    def _match_by_keywords(self, description: str) -> List[str]:
        """Find workers by extracting skills from task description keywords.

        Second tier of matching per D-02. Uses the static keyword map
        to parse the description and find workers with matching skills.
        Returns deduplicated list of worker IDs.

        Args:
            description: The task description string.

        Returns:
            Deduplicated list of worker IDs matching extracted skills.
        """
        skills = extract_skills_from_description(description)
        if not skills:
            logger.debug("No skills extracted from description")
            return []

        all_workers: List[str] = []
        for skill in skills:
            workers = self._registry.find_workers_by_skill(skill)
            all_workers.extend(workers)

        # Deduplicate while preserving order
        seen = set()
        deduplicated = []
        for w in all_workers:
            if w not in seen:
                seen.add(w)
                deduplicated.append(w)

        logger.debug(
            "Keyword-based skill match",
            extracted_skills=skills,
            worker_count=len(deduplicated),
            workers=deduplicated,
        )
        return deduplicated

    def _select_least_loaded(self, worker_ids: List[str]) -> Optional[str]:
        """Select the worker with the fewest active tasks.

        Per D-14, least-loaded strategy: picks worker with lowest
        active_count that is below max_concurrent_tasks. Per D-15,
        ties broken alphabetically for determinism.

        Args:
            worker_ids: Candidate worker IDs to evaluate.

        Returns:
            The selected worker ID, or None if no workers available.
        """
        if not worker_ids:
            return None

        candidates: List[tuple[int, str]] = []

        for worker_id in worker_ids:
            profile = self._registry.get(worker_id)
            if profile is None:
                continue

            active_count = self._queue.active_count()
            if active_count >= profile.max_concurrent_tasks:
                logger.debug(
                    "Worker at capacity, excluded from least-loaded",
                    worker_id=worker_id,
                    active_count=active_count,
                    max_concurrent=profile.max_concurrent_tasks,
                )
                continue

            candidates.append((active_count, worker_id))

        if not candidates:
            logger.debug("No available workers for least-loaded selection")
            return None

        # Sort by active_count (ascending), then alphabetically for ties
        candidates.sort(key=lambda x: (x[0], x[1]))
        selected: str = candidates[0][1]

        logger.info(
            "Least-loaded worker selected",
            worker_id=selected,
            active_count=candidates[0][0],
            candidates_count=len(candidates),
        )
        return selected
