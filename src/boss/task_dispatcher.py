"""Task dispatcher — dispatches tasks to worker bots via Telegram API.

Receives tasks from the task queue, selects appropriate workers based on
skill requirements, and sends task messages via Telegram sendMessage.

Star topology: Boss <-> Worker only. Workers cannot communicate directly.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from src.config.agent_profile import AgentProfile, AgentRegistry
from src.config.skill_keywords import extract_skills_from_description

from .task_queue import QueuedTask, TaskPriority, TaskQueue
from .task_result import TaskResult
from .task_timeout import TaskTimeoutManager

logger = structlog.get_logger()

# Rate limit: max 1 dispatch per second (T-01-09 DoS mitigation)
DISPATCH_INTERVAL_SECONDS = 1.0

# Dispatch order for multi-skill subtasks per D-08.
# Lower index = dispatched first.
SKILL_DISPATCH_ORDER: List[str] = [
    "code_generation",
    "unit_testing",
    "debugging",
    "refactoring",
    "documentation",
    "web_research",
    "architecture_review",
    "code_review",
    "integration_testing",
    "bug_detection",
]


class TaskDispatcher:
    """Dispatches tasks from queue to worker bots via Telegram API."""

    def __init__(
        self,
        task_queue: Any,  # TaskQueue or PersistentQueue
        agent_registry: AgentRegistry,
        bot_manager: Any,  # BotManager — avoid circular import
        boss_chat_id: int,
        worker_executors: Optional[Dict[str, Any]] = None,
        bot_id: str = "boss",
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
        self._bot_id = bot_id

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
        1. Select worker via skill matching (exact -> keyword -> least-loaded)
        2. If no match: fallback notification to user
        3. Check authorization (can_dispatch_to)
        4. Check availability (active_count < max_concurrent_tasks)
        5. Direct dispatch via WorkerExecutor if available, else Telegram sendMessage
        """
        worker_id = await self._select_worker(task)

        if worker_id is None:
            # No matching worker — notify user with fallback options
            await self._notify_fallback(task)
            return

        # Try each worker until one accepts
        dispatched = False
        for candidate_id in [worker_id]:
            profile = self._registry.get(candidate_id)
            if profile is None:
                continue

            # Check authorization: Boss must be allowed to dispatch to this worker
            boss_profile = self._registry.get("boss")
            if boss_profile and not boss_profile.can_dispatch(candidate_id):
                logger.warning(
                    "Boss not authorized to dispatch to worker",
                    worker_id=candidate_id,
                )
                continue

            # Check availability
            active_count = self._queue.active_count()
            if active_count >= profile.max_concurrent_tasks:
                logger.debug(
                    "Worker at capacity, skipping",
                    worker_id=candidate_id,
                    active_count=active_count,
                    max_concurrent=profile.max_concurrent_tasks,
                )
                continue

            # Prefer direct dispatch if WorkerExecutor available
            worker_executor = self._bot_manager.get_worker_executor(candidate_id)
            if worker_executor is not None:
                success = await self._direct_dispatch(task, candidate_id, worker_executor)
            else:
                # Fallback: sendMessage via Telegram
                success = await self._send_task_message(task, candidate_id)

            if success:
                self._queue.mark_active(task.task_id)
                # Persist dispatch state if using persistent queue
                if hasattr(self._queue, "mark_dispatched"):
                    await self._queue.mark_dispatched(task.task_id, candidate_id)
                self._timeout_manager.start_timeout(
                    task.task_id, task.timeout_seconds
                )
                logger.info(
                    "Task dispatched",
                    task_id=task.task_id,
                    worker_id=candidate_id,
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

    # --- Skill routing: _select_worker chain + fallback ---

    async def _select_worker(self, task: QueuedTask) -> Optional[str]:
        """Select a worker for the task using two-tier matching.

        Per D-18, chain: exact match -> keyword match -> None.
        Per D-13, no graceful degradation (no fallback to any worker).

        Args:
            task: The queued task to match a worker for.

        Returns:
            Selected worker ID, or None if no match found.
        """
        # Tier 1: Exact skill match
        if task.skill_required and task.skill_required.lower() != "any":
            exact_workers = self._match_by_exact_skill(task.skill_required)
            if exact_workers:
                selected = self._select_least_loaded(exact_workers)
                if selected:
                    logger.info(
                        "Worker selected via exact skill match",
                        task_id=task.task_id,
                        worker_id=selected,
                        skill=task.skill_required,
                    )
                    return selected

        # Tier 2: Keyword-based match
        keyword_workers = self._match_by_keywords(task.description)
        if keyword_workers:
            selected = self._select_least_loaded(keyword_workers)
            if selected:
                logger.info(
                    "Worker selected via keyword match",
                    task_id=task.task_id,
                    worker_id=selected,
                    description_preview=task.description[:80],
                )
                return selected

        # No match — per D-13, do NOT fall back to any worker
        logger.warning(
            "No worker found for task",
            task_id=task.task_id,
            skill_required=task.skill_required,
        )
        return None

    async def _notify_fallback(self, task: QueuedTask) -> None:
        """Notify user when no worker matches the task requirements.

        Per D-09 and D-10, sends message with inline keyboard offering
        [Queue task] and [Cancel] options. Per D-22, callback data
        format: skill_queue:{task_id} and skill_cancel:{task_id}.

        Args:
            task: The task that could not be dispatched.
        """
        keyboard = [
            [
                InlineKeyboardButton(
                    "Queue task",
                    callback_data=f"skill_queue:{task.task_id}",
                ),
                InlineKeyboardButton(
                    "Cancel",
                    callback_data=f"skill_cancel:{task.task_id}",
                ),
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        skill_info = (
            f"skill '{task.skill_required}'"
            if task.skill_required and task.skill_required != "any"
            else "matching skills"
        )

        message = (
            f"\u26a0\ufe0f No worker found with {skill_info} for task:\n"
            f"{task.description[:200]}"
        )

        await self._notify_user(message, reply_markup=reply_markup)

        # Create task in queue so callback handlers can find it
        fallback_task = QueuedTask(
            task_id=task.task_id,
            type="user_dispatch",
            description=task.description,
            skill_required=task.skill_required,
            priority=task.priority,
            timeout_seconds=task.timeout_seconds,
            callback_chat_id=task.callback_chat_id,
            metadata={**task.metadata, "fallback_pending": True},
        )
        await self._queue.enqueue(fallback_task)

        logger.info(
            "Fallback notification sent to user",
            task_id=task.task_id,
            skill_required=task.skill_required,
        )

    # --- Callback handling for queue/cancel decisions ---

    async def handle_skill_queue_callback(self, task_id: str) -> bool:
        """Handle Queue button click from fallback inline keyboard.

        Per D-11: Re-enqueue the task with fallback_status=queued_no_worker.

        Args:
            task_id: The task identifier from callback data.

        Returns:
            True if task was found and re-enqueued, False otherwise.
        """
        active_tasks = self._queue.get_active_tasks()
        if task_id not in active_tasks:
            logger.warning(
                "Queue callback for unknown task",
                task_id=task_id,
            )
            return False

        # If task was previously dispatched, reset to pending
        if hasattr(self._queue, "reset_to_pending"):
            bot_id = getattr(self._queue, "_bot_id", "default")
            await self._queue.reset_to_pending(task_id, bot_id)

        logger.info(
            "Task queued via fallback",
            task_id=task_id,
        )
        return True

    async def handle_skill_cancel_callback(self, task_id: str) -> bool:
        """Handle Cancel button click from fallback inline keyboard.

        Per D-12: Mark task as failed with reason=no_matching_worker.

        Args:
            task_id: The task identifier from callback data.

        Returns:
            True if task was found and marked failed, False otherwise.
        """
        active_tasks = self._queue.get_active_tasks()
        if task_id not in active_tasks:
            logger.warning(
                "Cancel callback for unknown task",
                task_id=task_id,
            )
            return False

        await self._queue.mark_failed(task_id)
        logger.info(
            "Task cancelled via fallback",
            task_id=task_id,
        )
        return True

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

    # --- DB persistence helper ---

    async def _enqueue_task_model(
        self, task: QueuedTask, parent_task_id: Optional[str]
    ) -> None:
        """Insert parent task into the persistent queue (DB + in-memory).

        Required before creating subtasks because the FK constraint
        parent_task_id REFERENCES task_queue_items(id) requires the parent
        to exist in the database first.

        Args:
            task: The QueuedTask to persist.
            parent_task_id: Parent task ID for subtasks, None for parent tasks.
        """
        from src.storage.models import TaskQueueItemModel

        model = TaskQueueItemModel(
            id=task.task_id,
            bot_id=self._bot_id,
            parent_task_id=parent_task_id,
            subtask_order=0,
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
        await self._queue._repo.enqueue(model)
        # Also add to in-memory queue
        await self._queue._queue.put(task)
        logger.info(
            "Parent task persisted to DB",
            task_id=task.task_id,
            parent_task_id=parent_task_id,
        )

    # --- Multi-skill sequential dispatch ---

    async def _dispatch_multi_skill(self, task: QueuedTask) -> None:
        """Dispatch a multi-skill task by splitting into sequential subtasks.

        Per D-05 and D-06:
        1. Extract skills from task description via keyword matching.
        2. If no skills extracted, fall back to single dispatch (_select_worker).
        3. For each skill, find matching worker and enqueue a subtask.
        4. If no workers match ANY skill, call _notify_fallback.
        5. If some skills match but not all, partial dispatch + warning.

        Subtask dispatch order follows SKILL_DISPATCH_ORDER.
        Per T-05-05, subtask count is capped at 10.

        Args:
            task: The queued task to potentially split into subtasks.
        """
        # If skill_required is explicit (not "any" or empty), use single dispatch
        if task.skill_required and task.skill_required.lower() != "any":
            worker_id = await self._select_worker(task)
            if worker_id is None:
                await self._notify_fallback(task)
            return

        # Extract all required skills from the description
        skills = extract_skills_from_description(task.description)

        if not skills:
            # No skills extracted — fall back to single dispatch
            worker_id = await self._select_worker(task)
            if worker_id is None:
                await self._notify_fallback(task)
            return

        # Cap subtask count (T-05-05 DoS mitigation)
        max_subtasks = 10
        if len(skills) > max_subtasks:
            skills = skills[:max_subtasks]
            logger.warning(
                "Multi-skill task capped to max_subtasks",
                task_id=task.task_id,
                original_skill_count=len(skills),
                capped_skill_count=max_subtasks,
            )

        # Sort skills by dispatch order (per D-08)
        skill_order_map = {s: i for i, s in enumerate(SKILL_DISPATCH_ORDER)}
        sorted_skills = sorted(skills, key=lambda s: skill_order_map.get(s, 999))

        # Find workers for each skill
        matched_skills: List[tuple[str, str]] = []  # (skill, worker_id)
        unmatched_skills: List[str] = []

        for skill in sorted_skills:
            workers = self._match_by_exact_skill(skill)
            if not workers:
                unmatched_skills.append(skill)
                continue

            worker = self._select_least_loaded(workers)
            if worker is None:
                unmatched_skills.append(skill)
                continue

            matched_skills.append((skill, worker))

        # If no skills matched at all, call fallback
        if not matched_skills:
            await self._notify_fallback(task)
            return

        # Create and enqueue subtasks for matched skills
        # First, ensure the parent task exists in the persistent queue
        # (required for the FK constraint on parent_task_id)
        await self._enqueue_task_model(task, parent_task_id=None)

        for i, (skill, worker_id) in enumerate(matched_skills):
            subtask = QueuedTask(
                task_id=f"{task.task_id}_sub_{skill}",
                type=task.type,
                description=task.description,
                skill_required=skill,
                priority=task.priority,
                timeout_seconds=task.timeout_seconds,
                callback_chat_id=task.callback_chat_id,
                metadata={
                    "parent_task_id": task.task_id,
                    "subtask_order": i,
                    "source": "telegram",
                },
            )

            await self._queue.enqueue(subtask)
            logger.info(
                "Multi-skill subtask enqueued",
                subtask_id=subtask.task_id,
                skill=skill,
                worker_id=worker_id,
                order=i,
            )

        # Notify user of dispatch
        subtask_parts = [f"[{s}]\u2192{w}" for s, w in matched_skills]
        message = (
            f"\U0001f680 Task split into {len(matched_skills)} subtasks: "
            f"{', '.join(subtask_parts)}"
        )
        await self._notify_user(message)

        # Warn about unmatched skills
        if unmatched_skills:
            logger.warning(
                "Multi-skill task has unmatched skills",
                task_id=task.task_id,
                unmatched_skills=unmatched_skills,
            )
            await self._notify_user(
                f"\u26a0\ufe0f No matching worker for skills: "
                f"{', '.join(unmatched_skills)}"
            )
