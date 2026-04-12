"""Task result parsing — structured result from worker replies.

Workers reply to Boss with task results. This module defines the
result format and provides parsing from Telegram message text.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Dict, Optional

import structlog

logger = structlog.get_logger()

# Maximum length for task output (Telegram message limit)
MAX_OUTPUT_LENGTH = 4096


@dataclass
class TaskResult:
    """Structured result from a worker task execution."""

    task_id: str
    worker_id: str
    success: bool
    output: str = ""
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    completed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        # Truncate output to Telegram message limit
        suffix = "...[truncated]"
        if len(self.output) > MAX_OUTPUT_LENGTH:
            self.output = self.output[: MAX_OUTPUT_LENGTH - len(suffix)] + suffix


def parse_task_result(
    message_text: str,
    worker_id: str,
) -> Optional[TaskResult]:
    """Parse a worker's reply message into a TaskResult.

    Expected format: JSON message with {task_id, success, output, error}.
    Non-JSON messages are logged but return None (cannot determine task_id
    without context — Phase 2 will add context-aware result matching).

    Args:
        message_text: Raw message text from worker.
        worker_id: Worker bot ID that sent the message.

    Returns:
        TaskResult if parseable, None if message is not a task result.
    """
    message_text = message_text.strip()

    # Try JSON parsing first
    if message_text.startswith("{"):
        try:
            data = json.loads(message_text)
            if "task_id" in data and "success" in data:
                # Validate required fields (T-01-08: strict schema)
                task_id = data["task_id"]
                success = data["success"]
                if not isinstance(task_id, str) or not task_id:
                    logger.warning("Invalid task_id in worker reply", worker_id=worker_id)
                    return None
                if not isinstance(success, bool):
                    logger.warning("Invalid success field in worker reply", worker_id=worker_id)
                    return None

                output = data.get("output", "")
                if isinstance(output, str) and len(output) > MAX_OUTPUT_LENGTH:
                    suffix = "...[truncated]"
                    output = output[: MAX_OUTPUT_LENGTH - len(suffix)] + suffix

                return TaskResult(
                    task_id=task_id,
                    worker_id=worker_id,
                    success=success,
                    output=output,
                    error=data.get("error"),
                    metadata=data.get("metadata", {}),
                )
        except json.JSONDecodeError:
            pass

    # Fallback: non-JSON message — cannot parse as task result
    logger.debug(
        "Non-JSON worker message, cannot parse as task result",
        worker_id=worker_id,
        message_preview=message_text[:100],
    )
    return None
