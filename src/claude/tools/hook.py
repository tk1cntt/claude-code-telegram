"""PreToolUse hook for delegate_task custom tool.

Intercepts Claude's delegate_task tool calls, enqueues the task via
PersistentQueue, and returns the result to Claude so it can continue
the conversation without blocking.
"""

import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import structlog

from ...boss.persistent_queue import PersistentQueue
from ...boss.task_queue import QueuedTask, TaskPriority
from ...config.agent_profile import AgentRegistry

logger = structlog.get_logger()


def make_delegate_task_hook(
    persistent_queue: PersistentQueue,
    agent_registry: AgentRegistry,
    boss_chat_id: int,
) -> Callable[..., Any]:
    """Return a PreToolUse hook that handles delegate_task tool calls.

    Args:
        persistent_queue: Queue to enqueue delegated tasks.
        agent_registry: Registry to find workers by skill.
        boss_chat_id: Chat ID for user notification callbacks.

    Returns:
        Async PreToolUse hook callback.
    """

    async def hook(
        input_data: Dict[str, Any],
        tool_use_id: Optional[str],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Intercept delegate_task calls, enqueue task, return result."""
        tool_name = input_data.get("tool_name", "")
        if tool_name != "delegate_task":
            return {}

        tool_input: Dict[str, Any] = input_data.get("tool_input", {})
        skill: str = tool_input.get("skill", "")
        description: str = tool_input.get("description", "")
        timeout_seconds: int = tool_input.get("timeout_seconds", 3600)

        # Validate skill — check if any worker has this skill
        worker_ids = agent_registry.find_workers_by_skill(skill)
        if not worker_ids:
            available = ", ".join(agent_registry.get_workers().keys())
            result_text = (
                f"❌ No worker bot available with skill '{skill}'. "
                f"Available workers: {available}. "
                f"Please delegate to a different skill or handle this yourself."
            )
            logger.warning(
                "delegate_task: no workers with requested skill",
                skill=skill,
            )
        else:
            # Generate unique task ID
            task_id = f"task_{uuid.uuid4().hex[:8]}"

            # Build QueuedTask
            queued_task = QueuedTask(
                task_id=task_id,
                type="delegated",
                description=description,
                skill_required=skill,
                priority=TaskPriority(1),  # normal
                timeout_seconds=timeout_seconds,
                callback_chat_id=boss_chat_id,
                metadata={
                    "source": "delegate_task_tool",
                    "delegated_at": time.time(),
                },
            )

            try:
                # Enqueue (non-blocking)
                await persistent_queue.enqueue(queued_task)

                worker_names = ", ".join(worker_ids)
                result_text = (
                    f"✅ Task delegated to {worker_names}:\n"
                    f"- Task ID: {task_id}\n"
                    f"- Skill: {skill}\n"
                    f"- Timeout: {timeout_seconds}s\n"
                    f"The worker will process this asynchronously. "
                    f"You can continue the conversation."
                )

                logger.info(
                    "Task delegated",
                    task_id=task_id,
                    skill=skill,
                    workers=worker_names,
                )

            except Exception as e:
                logger.error(
                    "delegate_task failed",
                    skill=skill,
                    error=str(e),
                )
                result_text = f"❌ Failed to delegate task: {e}"

        # Return tool result to Claude via hook
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "toolResult": {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": [{"type": "text", "text": result_text}],
                },
            }
        }

    return hook
