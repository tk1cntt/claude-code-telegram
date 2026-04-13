"""Claude-callable tools for worker delegation.

Provides `delegate_task` — a custom tool Claude can call to enqueue work
for a worker bot without blocking the current conversation.

When Claude calls this tool:
  1. Task is enqueued to PersistentQueue (non-blocking)
  2. TaskDispatcher (background loop) picks it up
  3. WorkerExecutor executes the task
  4. ResultHandler publishes TaskCompletedEvent/TaskFailedEvent
  5. User is notified via Telegram

Claude continues the conversation immediately after the tool returns.
"""

import time
import uuid
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import structlog

if TYPE_CHECKING:
    from ...boss.persistent_queue import PersistentQueue
    from ...config.agent_profile import AgentRegistry

logger = structlog.get_logger()


class DelegateTaskTool:
    """Enqueue a task for a worker bot. Callable by Claude as a custom tool.

    This tool is registered via the PreToolUse hook mechanism, making it
    available as a tool Claude can call during conversation.
    """

    name = "delegate_task"
    description = (
        "Delegate a task to a worker bot (coder, researcher, or qa). "
        "The task runs asynchronously — you can continue the conversation "
        "immediately after calling this tool. The worker's result will be "
        "reported to the user separately via notification."
    )
    parameters = {
        "type": "object",
        "properties": {
            "skill": {
                "type": "string",
                "description": (
                    "Required worker skill: 'code_generation', 'code_review', "
                    "'debugging', 'refactoring', 'web_research', "
                    "'codebase_analysis', 'architecture_review', "
                    "'documentation', 'unit_testing', 'integration_testing', "
                    "'test_coverage', 'bug_detection'"
                ),
                "enum": [
                    "code_generation",
                    "code_review",
                    "debugging",
                    "refactoring",
                    "web_research",
                    "codebase_analysis",
                    "architecture_review",
                    "documentation",
                    "unit_testing",
                    "integration_testing",
                    "test_coverage",
                    "bug_detection",
                ],
            },
            "description": {
                "type": "string",
                "description": (
                    "Detailed task description. Be specific about what "
                    "the worker should do, expected output format, and "
                    "any constraints."
                ),
            },
            "timeout_seconds": {
                "type": "integer",
                "description": (
                    "Maximum execution time in seconds. "
                    "Default: 3600 (1 hour). "
                    "Research tasks: 1800, code tasks: 7200, test tasks: 1800."
                ),
                "default": 3600,
            },
        },
        "required": ["skill", "description"],
    }

    def __init__(
        self,
        persistent_queue: "PersistentQueue",
        agent_registry: "AgentRegistry",
        boss_chat_id: int,
    ) -> None:
        """Initialize delegate task tool.

        Args:
            persistent_queue: Queue to enqueue the task.
            agent_registry: Registry to find available workers.
            boss_chat_id: Chat ID for user notification.
        """
        self._queue = persistent_queue
        self._registry = agent_registry
        self._boss_chat_id = boss_chat_id

    async def execute(
        self,
        skill: str,
        description: str,
        timeout_seconds: int = 3600,
        **kwargs: Any,
    ) -> str:
        """Enqueue a task for worker delegation.

        Args:
            skill: Required worker skill for task matching.
            description: Detailed task description.
            timeout_seconds: Max execution time in seconds.

        Returns:
            Success message with task ID, or error message if enqueue fails.
        """
        try:
            # Validate skill — check if any worker has this skill
            worker_ids = self._registry.find_workers_by_skill(skill)
            if not worker_ids:
                logger.warning(
                    "delegate_task: no workers with requested skill",
                    skill=skill,
                )
                return (
                    f"❌ No worker bot available with skill '{skill}'. "
                    f"Available workers: {', '.join(self._registry.get_workers().keys())}. "
                    f"Please delegate to a different skill or handle this yourself."
                )

            # Generate unique task ID
            task_id = f"task_{uuid.uuid4().hex[:8]}"

            # Build QueuedTask
            from ...boss.task_queue import QueuedTask, TaskPriority

            queued_task = QueuedTask(
                task_id=task_id,
                type="delegated",
                description=description,
                skill_required=skill,
                priority=TaskPriority(1),  # normal
                timeout_seconds=timeout_seconds,
                callback_chat_id=self._boss_chat_id,
                metadata={
                    "source": "delegate_task_tool",
                    "delegated_at": time.time(),
                },
            )

            # Enqueue (non-blocking)
            await self._queue.enqueue(queued_task)

            worker_names = ", ".join(worker_ids)
            logger.info(
                "Task delegated",
                task_id=task_id,
                skill=skill,
                workers=worker_names,
            )

            return (
                f"✅ Task delegated to {worker_names}:\n"
                f"- Task ID: {task_id}\n"
                f"- Skill: {skill}\n"
                f"- Timeout: {timeout_seconds}s\n"
                f"The worker will process this asynchronously. "
                f"You can continue the conversation."
            )

        except Exception as e:
            logger.error(
                "delegate_task failed",
                skill=skill,
                error=str(e),
            )
            return f"❌ Failed to delegate task: {e}"
