"""Worker health monitoring — health check replies and boss-side pings.

WorkerHealthMonitor runs on the worker side, replying to Boss health check
messages with structured JSON status.

BossHealthChecker runs on the Boss side, pinging all workers periodically.
"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, Optional

import structlog
from telegram import Update
from telegram.ext import ContextTypes

from ...config.agent_profile import AgentRegistry

logger = structlog.get_logger()


class WorkerHealthMonitor:
    """Runs on worker bots, replies to Boss health check messages.

    Only responds to messages starting with '{"type": "health_check"'
    to prevent spoofing (T-02-06).
    """

    HEALTH_CHECK_PREFIX = '{"type": "health_check"'

    def __init__(
        self,
        bot_id: str,
        event_bus: Any,
        approved_directory: str,
    ) -> None:
        """Initialize WorkerHealthMonitor.

        Args:
            bot_id: This worker's bot identifier.
            event_bus: Shared EventBus (for future event integration).
            approved_directory: Worker's approved working directory.
        """
        self._bot_id = bot_id
        self._event_bus = event_bus
        self._approved_directory = approved_directory
        self._active_tasks: Dict[str, str] = {}
        self._last_completed_at: Optional[datetime] = None
        self._status: str = "idle"

    async def handle_message(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle incoming messages -- reply only to health checks.

        Args:
            update: Telegram update containing the message.
            context: Telegram context with bot_data.
        """
        if update.message is None or update.message.text is None:
            return

        text = update.message.text.strip()

        if not text.startswith(self.HEALTH_CHECK_PREFIX):
            return

        try:
            health_check = json.loads(text)
            logger.debug(
                "Health check received",
                bot_id=self._bot_id,
                timestamp=health_check.get("timestamp"),
            )
        except json.JSONDecodeError:
            logger.debug("Invalid health check JSON, ignoring", bot_id=self._bot_id)
            return

        response = {
            "type": "health_response",
            "bot_id": self._bot_id,
            "status": self._status,
            "active_tasks": len(self._active_tasks),
            "last_task_completed_at": (
                self._last_completed_at.isoformat()
                if self._last_completed_at
                else None
            ),
        }

        boss_chat_id = context.bot_data.get("boss_chat_id")
        if boss_chat_id is None:
            logger.warning(
                "Cannot reply to health check -- boss_chat_id not in context",
                bot_id=self._bot_id,
            )
            return

        try:
            await context.bot.send_message(
                chat_id=boss_chat_id,
                text=json.dumps(response),
            )
            logger.debug(
                "Health check response sent",
                bot_id=self._bot_id,
                status=self._status,
            )
        except Exception as e:
            logger.error(
                "Failed to send health check response",
                bot_id=self._bot_id,
                error=str(e),
            )

    def mark_task_active(self, task_id: str) -> None:
        """Mark a task as actively executing.

        Args:
            task_id: The task identifier.
        """
        self._active_tasks[task_id] = "working"
        self._status = "working"

    def mark_task_complete(self, task_id: str) -> None:
        """Mark a task as completed.

        Args:
            task_id: The task identifier.
        """
        self._active_tasks.pop(task_id, None)
        self._last_completed_at = datetime.now(UTC)
        self._status = "idle" if not self._active_tasks else "working"


class BossHealthChecker:
    """Runs on the Boss side, pings workers periodically.

    Iterates all registered workers and sends health check messages
    via each worker bot's Telegram API.
    """

    def __init__(
        self,
        agent_registry: AgentRegistry,
        bot_manager: Any,
        persistent_queue: Any,
        check_interval: int = 60,
    ) -> None:
        """Initialize BossHealthChecker.

        Args:
            agent_registry: AgentRegistry to discover workers.
            bot_manager: BotManager to access bot instances.
            persistent_queue: PersistentQueue for worker chat IDs.
            check_interval: Seconds between health check rounds.
        """
        self._agent_registry = agent_registry
        self._bot_manager = bot_manager
        self._persistent_queue = persistent_queue
        self._check_interval = check_interval
        self._running = False
        self._check_task: Optional[asyncio.Task] = None
        self._worker_chat_ids: Dict[str, int] = {}

    def register_worker_chat_id(self, worker_id: str, chat_id: int) -> None:
        """Register a worker's chat ID for health check delivery.

        Args:
            worker_id: The worker bot identifier.
            chat_id: The Telegram chat_id for Boss<->Worker private chat.
        """
        self._worker_chat_ids[worker_id] = chat_id

    async def start(self) -> None:
        """Start the health check loop."""
        self._running = True
        self._check_task = asyncio.create_task(
            self._health_check_loop(),
            name="boss-health-checker",
        )
        logger.info(
            "Boss health checker started",
            check_interval=self._check_interval,
        )

    async def stop(self) -> None:
        """Stop the health check loop."""
        self._running = False
        if self._check_task:
            self._check_task.cancel()
            try:
                await self._check_task
            except asyncio.CancelledError:
                pass
        logger.info("Boss health checker stopped")

    async def _health_check_loop(self) -> None:
        """Periodically ping all workers."""
        workers = self._agent_registry.get_workers()

        while self._running:
            for worker_id, profile in workers.items():
                try:
                    worker_bot = self._bot_manager.get_bot(worker_id)
                    if worker_bot is None or worker_bot.app is None:
                        logger.debug(
                            "Worker bot not available for health check",
                            worker_id=worker_id,
                        )
                        continue

                    worker_chat_id = self._resolve_worker_chat_id(
                        worker_id, profile
                    )
                    if worker_chat_id is None:
                        logger.debug(
                            "No chat_id for worker health check",
                            worker_id=worker_id,
                        )
                        continue

                    health_check = {
                        "type": "health_check",
                        "timestamp": datetime.now(UTC).isoformat(),
                    }

                    await worker_bot.app.bot.send_message(
                        chat_id=worker_chat_id,
                        text=json.dumps(health_check),
                    )
                    logger.debug(
                        "Health check sent to worker",
                        worker_id=worker_id,
                        chat_id=worker_chat_id,
                    )
                except Exception as e:
                    logger.warning(
                        "Health check failed for worker",
                        worker_id=worker_id,
                        error=str(e),
                    )

            try:
                await asyncio.sleep(self._check_interval)
            except asyncio.CancelledError:
                break

    def _resolve_worker_chat_id(
        self, worker_id: str, profile: Any
    ) -> Optional[int]:
        """Resolve worker chat_id from registered map or approved directory.

        Args:
            worker_id: The worker bot identifier.
            profile: AgentProfile for the worker.

        Returns:
            Worker chat_id as int, or None if not available.
        """
        # Check runtime-registered chat IDs first
        if worker_id in self._worker_chat_ids:
            return self._worker_chat_ids[worker_id]

        # Fallback: derive from approved_directory name if parseable
        if profile.approved_directory:
            dir_path = Path(profile.approved_directory)
            dir_name = dir_path.name
            try:
                return int(dir_name)
            except (ValueError, TypeError):
                pass

        return None
