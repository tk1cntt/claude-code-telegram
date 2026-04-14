"""Worker-side background task that reports execution status to Boss.

TaskStatusReporter runs as an independent asyncio.Task alongside main task
execution, sending status updates to the Boss chat every N seconds via
Telegram Bot API.
"""

import asyncio
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import structlog

from ...events.types import TaskStatusEvent

if TYPE_CHECKING:
    from ...events.bus import EventBus

logger = structlog.get_logger()


class TaskStatusReporter:
    """Worker-side background task that reports execution status to Boss."""

    def __init__(
        self,
        worker_bot: Any,
        task_id: str,
        boss_chat_id: int,
        status_interval: int = 30,
        event_bus: Optional["EventBus"] = None,
        bot_id: str = "default",
        status_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Initialize TaskStatusReporter.

        Args:
            worker_bot: ClaudeCodeBot instance for Telegram API calls.
            task_id: The task identifier being executed.
            boss_chat_id: Telegram chat_id to deliver status messages.
            status_interval: Seconds between status updates.
            event_bus: Shared EventBus for publishing TaskStatusEvent.
            bot_id: This worker's bot identifier.
            status_state: Mutable dict shared with WorkerExecutor for live state.
        """
        self._worker_bot = worker_bot
        self._task_id = task_id
        self._boss_chat_id = boss_chat_id
        self._status_interval = status_interval
        self._event_bus = event_bus
        self._bot_id = bot_id
        self._status_state = status_state or {}
        self._status_message_id: Optional[int] = None
        self._running = False
        self._report_task: Optional[asyncio.Task] = None
        self._start_time: float = 0.0

    async def start(self) -> None:
        """Start the status reporting loop as a background task."""
        self._running = True
        self._start_time = time.monotonic()
        self._report_task = asyncio.create_task(
            self._report_loop(),
            name=f"status-reporter-{self._task_id}",
        )
        logger.debug(
            "Status reporter started",
            task_id=self._task_id,
            interval=self._status_interval,
        )

    async def stop(self) -> None:
        """Stop the status reporting loop gracefully."""
        self._running = False
        if self._report_task:
            self._report_task.cancel()
            try:
                await self._report_task
            except asyncio.CancelledError:
                pass
        logger.debug("Status reporter stopped", task_id=self._task_id)

    async def _report_loop(self) -> None:
        """Report status every status_interval seconds."""
        try:
            while self._running:
                await asyncio.sleep(self._status_interval)
                if self._running:
                    await self._send_status()
        except asyncio.CancelledError:
            logger.debug(
                "Status reporter cancelled",
                task_id=self._task_id,
            )
        except Exception:
            logger.exception(
                "Status reporter crashed",
                task_id=self._task_id,
            )

    async def _send_status(self) -> None:
        """Send status update to Boss via Telegram."""
        try:
            status = self._build_status()
            text = self._format_status(status)

            bot = self._worker_bot.app.bot
            if self._status_message_id is not None:
                await bot.edit_message_text(
                    chat_id=self._boss_chat_id,
                    message_id=self._status_message_id,
                    text=text,
                )
            else:
                msg = await bot.send_message(
                    chat_id=self._boss_chat_id,
                    text=text,
                )
                self._status_message_id = msg.message_id

            # Publish event for Boss-side monitoring
            if self._event_bus:
                await self._event_bus.publish(
                    TaskStatusEvent(
                        task_id=self._task_id,
                        worker_bot_id=self._bot_id,
                        phase=status.get("phase", "unknown"),
                        tool_name=status.get("tool_name", ""),
                        files_modified=status.get("files_modified", []),
                        elapsed_seconds=status.get("elapsed_seconds", 0.0),
                        session_id=status.get("session_id"),
                        bot_id=self._bot_id,
                    )
                )
        except Exception:
            logger.exception(
                "Failed to send status",
                task_id=self._task_id,
            )

    def _build_status(self) -> Dict[str, Any]:
        """Build status dict from shared state and elapsed time."""
        elapsed = time.monotonic() - self._start_time
        return {
            "task_id": self._task_id,
            "phase": self._status_state.get("phase", "unknown"),
            "tool_name": self._status_state.get("tool_name", ""),
            "files_modified": self._status_state.get("files_modified", []),
            "elapsed_seconds": round(elapsed, 1),
            "session_id": self._status_state.get("session_id"),
        }

    def _format_status(self, status: Dict[str, Any]) -> str:
        """Format status dict into human-readable Telegram message."""
        elapsed_min = int(status["elapsed_seconds"] // 60)
        elapsed_sec = int(status["elapsed_seconds"] % 60)
        files_list = status.get("files_modified", [])
        files = ", ".join(files_list[:5])
        if len(files_list) > 5:
            files += f" (+{len(files_list) - 5} more)"

        return (
            f"\U0001f4cb Task: {status['task_id']}\n"
            f"\u2699\ufe0f Worker: {self._bot_id}\n"
            f"\U0001f504 Phase: {status['phase']}\n"
            f"\U0001f527 Current tool: {status.get('tool_name') or 'idle'}\n"
            f"\U0001f4c1 Files: {files or 'none'}\n"
            f"\u23f1\ufe0f Elapsed: {elapsed_min}m {elapsed_sec}s"
        )
