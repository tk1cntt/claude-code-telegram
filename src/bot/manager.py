"""BotManager — manages creation, lifecycle, and health tracking of N ClaudeCodeBot instances.

Replaces the single-bot create_application() pattern in main.py.
"""

import asyncio
from copy import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Dict, List, Literal, Optional

import structlog

from src.config.loader import create_bot_settings
from src.config.multi_bot import BotConfig, MultiBotConfig
from src.config.settings import Settings
from src.storage.facade import Storage

from .core import ClaudeCodeBot

logger = structlog.get_logger()

BotStatus = Literal["initializing", "running", "stopped", "error"]


@dataclass
class BotHealth:
    """Health tracking data for a single bot instance."""

    bot_id: str
    status: BotStatus
    last_heartbeat: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class BotManager:
    """Manages creation, lifecycle, and health tracking of N ClaudeCodeBot instances."""

    def __init__(
        self,
        multi_config: MultiBotConfig,
        global_settings: Settings,
        storage: Storage,
        bot_settings_list: Optional[List[Settings]] = None,
        agent_registry: Optional[Any] = None,
        persistent_queue: Optional[Any] = None,
    ) -> None:
        """Initialize BotManager with config references.

        Args:
            multi_config: Multi-bot YAML configuration
            global_settings: Global Settings loaded from .env
            storage: Shared Storage instance (multi-tenant from Phase 9)
            bot_settings_list: Optional per-bot Settings list. If None,
                created from multi_config + global_settings.
            agent_registry: AgentRegistry for worker discovery.
            persistent_queue: PersistentQueue for task delegation.
        """
        self.multi_config = multi_config
        self.global_settings = global_settings
        self.storage = storage
        self._bot_registry: Dict[str, BotHealth] = {}
        self._bot_instances: Dict[str, ClaudeCodeBot] = {}
        self._bot_tasks: Dict[str, asyncio.Task] = {}
        self._agent_registry = agent_registry
        self._persistent_queue = persistent_queue
        self._task_dispatcher: Any = None
        # Worker executors keyed by bot_id, populated during _create_bot_instance
        self._worker_executors: Dict[str, Any] = {}

        # Build per-bot settings map if provided
        self._bot_settings: Dict[str, Settings] = {}
        if bot_settings_list is not None:
            for bc, bs in zip(multi_config.bots, bot_settings_list):
                self._bot_settings[bc.id] = bs
        else:
            for bc in multi_config.bots:
                self._bot_settings[bc.id] = create_bot_settings(bc, global_settings)

    # --- Health tracking ---

    def _init_health(self, bot_id: str) -> None:
        """Create BotHealth entry with status 'initializing'."""
        self._bot_registry[bot_id] = BotHealth(
            bot_id=bot_id,
            status="initializing",
        )
        logger.info("Bot health initialized", bot_id=bot_id)

    def _update_health(
        self,
        bot_id: str,
        status: BotStatus,
        error_message: Optional[str] = None,
    ) -> None:
        """Update BotHealth status and heartbeat timestamp."""
        if bot_id not in self._bot_registry:
            self._init_health(bot_id)

        health = self._bot_registry[bot_id]
        health.status = status
        health.last_heartbeat = datetime.now(UTC)
        health.error_message = error_message

        logger.info(
            "Bot health updated",
            bot_id=bot_id,
            status=status,
            error_message=error_message,
        )

    @property
    def health_registry(self) -> Dict[str, BotHealth]:
        """Return a copy of the health registry."""
        return {k: copy(v) for k, v in self._bot_registry.items()}

    # --- Bot instance access ---

    def get_bot(self, bot_id: str) -> Optional[ClaudeCodeBot]:
        """Return ClaudeCodeBot instance or None."""
        return self._bot_instances.get(bot_id)

    def get_worker_executor(self, bot_id: str) -> Optional[Any]:
        """Return WorkerExecutor for a worker bot, or None."""
        return self._worker_executors.get(bot_id)

    def get_bot_ids(self) -> List[str]:
        """Return list of registered bot IDs."""
        return list(self._bot_instances.keys())

    @property
    def bot_count(self) -> int:
        """Return number of registered bot instances."""
        return len(self._bot_instances)

    @property
    def is_multi_bot(self) -> bool:
        """Return True if more than 1 bot is registered."""
        return self.bot_count > 1

    def get_bot_task(self, bot_id: str) -> Optional[asyncio.Task]:
        """Return the polling loop Task for a bot, or None."""
        return self._bot_tasks.get(bot_id)

    # --- Bot instance factory ---

    def _create_bot_instance(
        self,
        bot_config: BotConfig,
        settings: Settings,
        storage: Storage,
        shared_bus: Any,
        shared_validator: Any,
    ) -> ClaudeCodeBot:
        """Create a fully wired ClaudeCodeBot instance with per-bot dependencies.

        Args:
            bot_config: Per-bot configuration from YAML
            settings: Per-bot Settings (from create_bot_settings)
            storage: Shared multi-tenant Storage
            shared_bus: Shared EventBus
            shared_validator: Shared SecurityValidator

        Returns:
            Initialized ClaudeCodeBot instance (not yet started)
        """
        from src.claude.facade import ClaudeIntegration
        from src.claude.sdk_integration import ClaudeSDKManager
        from src.claude.session import SessionManager
        from src.storage.session_storage import SQLiteSessionStorage
        from src.security.auth import (
            AuthenticationManager,
            WhitelistAuthProvider,
            TokenAuthProvider,
            InMemoryTokenStorage,
        )
        from src.security.rate_limiter import RateLimiter
        from src.security.audit import AuditLogger, InMemoryAuditStorage

        bot_id = bot_config.id
        self._init_health(bot_id)

        # --- Per-bot Claude integration ---
        session_storage = SQLiteSessionStorage(storage.db_manager)
        session_manager = SessionManager(settings, session_storage)
        sdk_manager = ClaudeSDKManager(settings, security_validator=shared_validator)
        claude_integration = ClaudeIntegration(
            config=settings,
            sdk_manager=sdk_manager,
            session_manager=session_manager,
        )

        # --- Per-bot authentication ---
        providers: list = []
        if settings.allowed_users:
            providers.append(WhitelistAuthProvider(settings.allowed_users))
        if settings.enable_token_auth:
            token_storage = InMemoryTokenStorage()
            providers.append(
                TokenAuthProvider(settings.auth_token_secret, token_storage)
            )
        if not providers and settings.development_mode:
            providers.append(WhitelistAuthProvider([], allow_all_dev=True))

        auth_manager = AuthenticationManager(providers)

        # --- Per-bot rate limiter ---
        rate_limiter = RateLimiter(settings)

        # --- Per-bot audit logger ---
        audit_storage = InMemoryAuditStorage()
        audit_logger = AuditLogger(audit_storage)

        # --- Build deps dict (matches create_application() keys) ---
        deps: Dict[str, Any] = {
            "claude_integration": claude_integration,
            "storage": storage,
            "auth_manager": auth_manager,
            "security_validator": shared_validator,
            "rate_limiter": rate_limiter,
            "audit_logger": audit_logger,
            "event_bus": shared_bus,
            "project_registry": None,
            "project_threads_manager": None,
            "bot_id": bot_id,
            "persistent_queue": self._persistent_queue,
            "task_dispatcher": self._task_dispatcher,
            "agent_registry": self._agent_registry,
        }

        # Worker mode setup for non-boss bots (flag only — actual setup after bot creation)
        is_worker = bot_id != "boss"

        # --- Create and store bot instance ---
        bot = ClaudeCodeBot(settings, deps)
        self._bot_instances[bot_id] = bot
        self._update_health(bot_id, "stopped")

        # Set worker_mode flag now that bot exists
        if is_worker:
            bot.worker_mode = True

            # Get approved directory from agent profile
            profile = None
            if self._agent_registry is not None:
                profile = self._agent_registry.get(bot_id)
            approved_dir = (
                str(profile.approved_directory)
                if profile and profile.approved_directory
                else "."
            )

            # Create WorkerExecutor for this worker (per-bot ClaudeIntegration ready)
            from src.bot.worker.execution import WorkerExecutor
            from src.bot.worker.health_monitor import WorkerHealthMonitor

            worker_executor = WorkerExecutor(
                claude_integration=claude_integration,
                event_bus=shared_bus,
                bot_id=bot_id,
                approved_directory=approved_dir,
                storage=storage,
                heartbeat_timeout=120,
                max_total_timeout=profile.timeout_seconds
                if profile
                else 14400,
                max_concurrent_tasks=profile.max_concurrent_tasks
                if profile
                else 1,
            )
            self._worker_executors[bot_id] = worker_executor
            deps["worker_executor"] = worker_executor

            health_monitor = WorkerHealthMonitor(
                bot_id=bot_id,
                event_bus=shared_bus,
                approved_directory=approved_dir,
            )
            deps["worker_health_monitor"] = health_monitor

        logger.info(
            "Bot instance created",
            bot_id=bot_id,
            status="stopped",
        )

        return bot

    # --- Lifecycle methods ---

    async def start_all_bots(
        self,
        shared_bus: Any,
        shared_validator: Any,
    ) -> List[tuple[str, bool]]:
        """Create, initialize, and launch all configured bot instances with retry.

        Implements partial start tolerance (D-09): if one bot fails after
        3 retries, other bots continue starting normally.

        Each bot's polling loop runs as a separate asyncio.Task so that
        blocking start of one bot does not prevent others from starting.

        Args:
            shared_bus: Shared EventBus instance
            shared_validator: Shared SecurityValidator instance

        Returns:
            List of (bot_id, success_bool) tuples for each bot attempted.
        """
        results: List[tuple[str, bool]] = []

        for bot_config in self.multi_config.bots:
            bot_id = bot_config.id
            success = await self._start_with_retry(
                bot_config, shared_bus, shared_validator
            )
            results.append((bot_id, success))

        return results

    async def _start_with_retry(
        self,
        bot_config: BotConfig,
        shared_bus: Any,
        shared_validator: Any,
    ) -> bool:
        """Start a single bot with up to 3 retries and exponential backoff.

        Creates the bot instance and launches bot.start() as an asyncio.Task.
        The bot.start() method handles its own initialization.

        Backoff delays: 1s, 2s, 4s between attempts.

        Args:
            bot_config: Per-bot configuration
            shared_bus: Shared EventBus
            shared_validator: Shared SecurityValidator

        Returns:
            True if bot started successfully, False otherwise.
        """
        bot_id = bot_config.id
        max_retries = 3
        backoff_delays = [1, 2, 4]

        for attempt in range(1, max_retries + 1):
            logger.info(
                "Starting bot",
                bot_id=bot_id,
                attempt=attempt,
                max_retries=max_retries,
            )

            try:
                # Create the bot instance (also initializes health entry)
                bot = self._create_bot_instance(
                    bot_config=bot_config,
                    settings=self._bot_settings.get(bot_config.id, self.global_settings),
                    storage=self.storage,
                    shared_bus=shared_bus,
                    shared_validator=shared_validator,
                )

                # Launch bot.start() as a background task with error handling.
                # bot.start() handles its own initialization internally,
                # so we do NOT call bot.initialize() here — that would
                # create duplicate polling sessions (409 Conflict).
                bot_task = asyncio.create_task(
                    self._bot_polling_loop(bot, bot_id),
                    name=f"bot-{bot_id}",
                )
                self._bot_tasks[bot_id] = bot_task

                # Give the bot a moment to initialize before marking it running
                await asyncio.sleep(0.5)
                if bot.app is not None:
                    self._update_health(bot_id, "running")
                    logger.info("Bot started successfully", bot_id=bot_id)
                    return True

            except Exception as e:
                logger.warning(
                    "Bot start failed",
                    bot_id=bot_id,
                    attempt=attempt,
                    error=str(e),
                    error_type=type(e).__name__,
                )

                # Clean up partial state before retrying
                self._bot_tasks.pop(bot_id, None)
                self._bot_instances.pop(bot_id, None)

                if attempt < max_retries:
                    delay = backoff_delays[attempt - 1]
                    logger.info(
                        "Retrying bot start",
                        bot_id=bot_id,
                        delay=delay,
                        next_attempt=attempt + 1,
                    )
                    await asyncio.sleep(delay)
                else:
                    error_msg = f"Failed after {max_retries} attempts: {type(e).__name__}: {e}"
                    self._update_health(bot_id, "error", error_message=error_msg)
                    logger.error(
                        "Bot start failed permanently",
                        bot_id=bot_id,
                        error=error_msg,
                    )
                    return False

        return False

    async def _bot_polling_loop(self, bot: ClaudeCodeBot, bot_id: str) -> None:
        """Run the bot's polling loop with error handling.

        This is launched as an asyncio.Task per bot. If the polling
        loop exits due to an error, the bot's health is updated.

        Args:
            bot: The ClaudeCodeBot instance
            bot_id: The bot identifier for logging
        """
        try:
            await bot.start()
        except Exception as e:
            logger.error(
                "Bot polling loop exited with error",
                bot_id=bot_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            self._update_health(bot_id, "error", error_message=str(e))

    async def shutdown(self, shared_services: Dict[str, Any]) -> None:
        """Graceful shutdown of all bots and per-bot integrations.

        Shutdown order (D-10):
        1. Stop all bots
        2. ClaudeIntegration shutdown for each per-bot integration
        3. Storage close (caller responsibility, not done here)

        The caller handles shared service shutdown (EventBus, Scheduler,
        NotificationService) after this returns.

        Args:
            shared_services: Dict containing shared service references.
                Expected keys: "claude_integration_factory" (for per-bot
                integrations), "storage".
        """
        logger.info("BotManager shutdown initiated")

        # Step 1: Stop all bots
        await self.stop_all_bots()

        # Step 2: Shutdown per-bot Claude integrations
        claude_factory = shared_services.get("claude_integration_factory")
        if claude_factory is not None:
            for bot_id, bot in self._bot_instances.items():
                integration = bot.deps.get("claude_integration")
                if integration is not None:
                    try:
                        await integration.shutdown()
                        logger.info(
                            "Per-bot Claude integration shutdown", bot_id=bot_id
                        )
                    except Exception as e:
                        logger.warning(
                            "Per-bot Claude integration shutdown failed",
                            bot_id=bot_id,
                            error=str(e),
                        )

        logger.info("BotManager shutdown complete")

    async def stop_all_bots(self) -> None:
        """Stop all running bot instances in reverse order.

        Cancels each bot's polling loop task, calls stop(), and updates health.
        """
        logger.info("Stopping all bots")

        bot_ids = list(self._bot_instances.keys())
        for bot_id in reversed(bot_ids):
            await self._shutdown_single_bot(bot_id)

        logger.info("All bots stopped")

    async def _shutdown_single_bot(self, bot_id: str) -> None:
        """Clean per-bot shutdown: cancel task, call stop(), update health.

        Args:
            bot_id: The bot identifier.
        """
        logger.info("Shutting down single bot", bot_id=bot_id)

        bot = self._bot_instances.get(bot_id)
        if bot is None:
            logger.debug(
                "_shutdown_single_bot: bot not found, no-op", bot_id=bot_id
            )
            return

        # Call bot.stop() which handles its own cleanup
        await bot.stop()
        self._update_health(bot_id, "stopped")

        logger.info("Single bot shutdown complete", bot_id=bot_id)

    # --- Health reporting ---

    def set_persistent_queue(self, queue: Any) -> None:
        """Set the persistent queue after initialization.

        Used when queue is created after BotManager but before task dispatch.
        """
        self._persistent_queue = queue
        # Update existing bot deps dict to include the queue
        for bot in self._bot_instances.values():
            if "persistent_queue" in bot.deps:
                bot.deps["persistent_queue"] = queue

    def set_task_dispatcher(self, dispatcher: Any) -> None:
        """Set the task dispatcher after initialization.

        Used when dispatcher is created after BotManager but before
        bot instances need access via context.bot_data.
        """
        self._task_dispatcher = dispatcher
        # Update existing bot deps dict to include the dispatcher
        for bot in self._bot_instances.values():
            if "task_dispatcher" in bot.deps:
                bot.deps["task_dispatcher"] = dispatcher

    def get_health_summary(self) -> str:
        """Return formatted text summary of all bot health statuses.

        Format:
        ```
        Bot Status (N bots)

        Bot ID       | Status    | Last Heartbeat
        -------------|-----------|----------------
        bot_alpha    | Running   | 2026-04-10 15:30
        bot_beta     | Error     | 2026-04-10 14:45
        ```

        Status icons: running=✅, error=❌, stopped=⏹, initializing=⏳

        Returns:
            Formatted string suitable for Telegram message display.
        """
        if not self._bot_registry:
            return "No bots configured"

        status_icons: Dict[BotStatus, str] = {
            "running": "✅",
            "error": "❌",
            "stopped": "⏹",
            "initializing": "⏳",
        }

        lines: List[str] = []
        bot_count = len(self._bot_registry)
        lines.append(f"Bot Status ({bot_count} bot{'s' if bot_count != 1 else ''})")
        lines.append("")

        # Calculate column widths
        max_bot_id = max(len(bh.bot_id) for bh in self._bot_registry.values())
        max_bot_id = max(max_bot_id, len("Bot ID"))
        status_col = 12  # "Initializing"
        heartbeat_col = 20  # "2026-04-10 15:30:00"

        header = (
            f"{'Bot ID':<{max_bot_id}} | {'Status':<{status_col}} | "
            f"{'Last Heartbeat':<{heartbeat_col}}"
        )
        separator = (
            f"{'-' * max_bot_id}-+-{'-' * status_col}-+-{'-' * heartbeat_col}"
        )

        lines.append(header)
        lines.append(separator)

        for bot_id, health in self._bot_registry.items():
            icon = status_icons.get(health.status, "?")
            status_label = health.status.capitalize()
            heartbeat = (
                health.last_heartbeat.strftime("%Y-%m-%d %H:%M:%S")
                if health.last_heartbeat
                else "N/A"
            )
            lines.append(
                f"{bot_id:<{max_bot_id}} | {icon} {status_label:<{status_col - 2}} | "
                f"{heartbeat:<{heartbeat_col}}"
            )

        return "\n".join(lines)
