"""Main entry point for Claude Code Telegram Bot."""

import argparse
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Any, Dict, Optional

# Unset CLAUDECODE so the bot can launch `claude` CLI subprocesses.
# When running inside Claude Code, this variable prevents nested sessions.
os.environ.pop("CLAUDECODE", None)

import structlog

from src import __version__
from src.bot.core import ClaudeCodeBot
from src.claude import (
    ClaudeIntegration,
    SessionManager,
)
from src.claude.sdk_integration import ClaudeSDKManager
from src.config.features import FeatureFlags
from src.config.loader import is_multi_bot_mode, load_all_bot_configs
from src.config.settings import Settings
from src.events.bus import EventBus
from src.events.handlers import AgentHandler
from src.events.middleware import EventSecurityMiddleware
from src.exceptions import ConfigurationError
from src.notifications.service import NotificationService
from src.projects import ProjectThreadManager, load_project_registry
from src.scheduler.scheduler import JobScheduler
from src.security.audit import AuditLogger, InMemoryAuditStorage
from src.security.auth import (
    AuthenticationManager,
    InMemoryTokenStorage,
    TokenAuthProvider,
    WhitelistAuthProvider,
)
from src.security.rate_limiter import RateLimiter
from src.security.validators import SecurityValidator
from src.storage.facade import Storage
from src.storage.session_storage import SQLiteSessionStorage


def setup_logging(debug: bool = False) -> None:
    """Configure structured logging."""
    level = logging.DEBUG if debug else logging.INFO

    # Configure standard logging
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stdout,
    )

    # Configure structlog
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            (
                structlog.processors.JSONRenderer()
                if not debug
                else structlog.dev.ConsoleRenderer()
            ),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Claude Code Telegram Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "--version", action="version", version=f"Claude Code Telegram Bot {__version__}"
    )

    parser.add_argument("--debug", action="store_true", help="Enable debug logging")

    parser.add_argument("--config-file", type=Path, help="Path to configuration file")

    return parser.parse_args()


async def create_application(config: Settings) -> Dict[str, Any]:
    """Create and configure the application components."""
    logger = structlog.get_logger()
    logger.info("Creating application components")

    features = FeatureFlags(config)

    # Check for multi-bot mode
    if is_multi_bot_mode():
        return await _create_multi_bot_application(config, features)

    # --- Single-bot mode (existing behavior unchanged) ---
    return await _create_single_bot_application(config, features)


async def _create_single_bot_application(
    config: Settings, features: FeatureFlags
) -> Dict[str, Any]:
    """Create application for single-bot mode (original behavior)."""
    logger = structlog.get_logger()

    # Initialize storage system
    storage = Storage(config.database_url)
    await storage.initialize()

    # Create security components
    providers = []

    # Add whitelist provider if users are configured
    if config.allowed_users:
        providers.append(WhitelistAuthProvider(config.allowed_users))

    # Add token provider if enabled
    if config.enable_token_auth:
        token_storage = InMemoryTokenStorage()  # TODO: Use database storage
        providers.append(TokenAuthProvider(config.auth_token_secret, token_storage))

    # Fall back to allowing all users in development mode
    if not providers and config.development_mode:
        logger.warning(
            "No auth providers configured"
            " - creating development-only allow-all provider"
        )
        providers.append(WhitelistAuthProvider([], allow_all_dev=True))
    elif not providers:
        raise ConfigurationError("No authentication providers configured")

    auth_manager = AuthenticationManager(providers)
    security_validator = SecurityValidator(
        config.approved_directory,
        disable_security_patterns=config.disable_security_patterns,
    )
    rate_limiter = RateLimiter(config)

    # Create audit storage and logger
    audit_storage = InMemoryAuditStorage()  # TODO: Use database storage in production
    audit_logger = AuditLogger(audit_storage)

    # Create Claude integration components with persistent storage
    session_storage = SQLiteSessionStorage(storage.db_manager)
    session_manager = SessionManager(config, session_storage)

    # Create Claude SDK manager and integration facade
    logger.info("Using Claude Python SDK integration")
    sdk_manager = ClaudeSDKManager(config, security_validator=security_validator)

    claude_integration = ClaudeIntegration(
        config=config,
        sdk_manager=sdk_manager,
        session_manager=session_manager,
    )

    # --- Event bus and agentic platform components ---
    event_bus = EventBus()

    # Event security middleware
    event_security = EventSecurityMiddleware(
        event_bus=event_bus,
        security_validator=security_validator,
        auth_manager=auth_manager,
    )
    event_security.register()

    # Agent handler — translates events into Claude executions
    agent_handler = AgentHandler(
        event_bus=event_bus,
        claude_integration=claude_integration,
        default_working_directory=config.approved_directory,
        default_user_id=config.allowed_users[0] if config.allowed_users else 0,
    )
    agent_handler.register()

    # Create bot with all dependencies
    dependencies = {
        "auth_manager": auth_manager,
        "security_validator": security_validator,
        "rate_limiter": rate_limiter,
        "audit_logger": audit_logger,
        "claude_integration": claude_integration,
        "storage": storage,
        "event_bus": event_bus,
        "project_registry": None,
        "project_threads_manager": None,
        "bot_id": "default",
    }

    bot = ClaudeCodeBot(config, dependencies)

    # Notification service and scheduler need the bot's Telegram Bot instance,
    # which is only available after bot.initialize(). We store placeholders
    # and wire them up in run_application() after initialization.

    logger.info("Application components created successfully")

    return {
        "bot": bot,
        "claude_integration": claude_integration,
        "storage": storage,
        "config": config,
        "features": features,
        "event_bus": event_bus,
        "agent_handler": agent_handler,
        "auth_manager": auth_manager,
        "security_validator": security_validator,
    }


async def _create_multi_bot_application(
    config: Settings, features: FeatureFlags
) -> Dict[str, Any]:
    """Create application for multi-bot mode using BotManager."""
    logger = structlog.get_logger()
    logger.info("Creating multi-bot application")

    # Load all bot configurations
    multi_config_path = Path(os.environ["MULTI_BOT_CONFIG"])
    global_settings, bot_settings_list = load_all_bot_configs(multi_config_path)

    # Load the multi-bot YAML config
    from src.config.multi_bot import load_multi_bot_config

    multi_config = load_multi_bot_config(multi_config_path)

    # Initialize shared storage system
    storage = Storage(global_settings.database_url)
    await storage.initialize()

    # Create shared security components
    providers = []

    if global_settings.allowed_users:
        providers.append(WhitelistAuthProvider(global_settings.allowed_users))

    if global_settings.enable_token_auth:
        token_storage = InMemoryTokenStorage()
        providers.append(
            TokenAuthProvider(global_settings.auth_token_secret, token_storage)
        )

    if not providers and global_settings.development_mode:
        logger.warning(
            "No auth providers configured"
            " - creating development-only allow-all provider"
        )
        providers.append(WhitelistAuthProvider([], allow_all_dev=True))
    elif not providers:
        raise ConfigurationError("No authentication providers configured")

    auth_manager = AuthenticationManager(providers)
    security_validator = SecurityValidator(
        global_settings.approved_directory,
        disable_security_patterns=global_settings.disable_security_patterns,
    )
    rate_limiter = RateLimiter(global_settings)

    # Create audit storage and logger
    audit_storage = InMemoryAuditStorage()
    audit_logger = AuditLogger(audit_storage)

    # Create shared event bus
    event_bus = EventBus()

    # Event security middleware
    event_security = EventSecurityMiddleware(
        event_bus=event_bus,
        security_validator=security_validator,
        auth_manager=auth_manager,
    )
    event_security.register()

    # Boss-side components: PersistentQueue, TaskDispatcher, ResultHandler
    # (WorkerExecutors are created per-bot inside BotManager._create_bot_instance)
    from src.boss.persistent_queue import PersistentQueue
    from src.boss.result_handler import ResultHandler
    from src.boss.task_dispatcher import TaskDispatcher
    from src.config.agent_profile import load_agent_profiles

    agent_registry = load_agent_profiles()

    # Create BotManager with AgentRegistry for worker discovery
    # (must be created before TaskDispatcher which needs it)
    from src.bot.manager import BotManager

    bot_manager = BotManager(
        multi_config, global_settings, storage,
        agent_registry=agent_registry,
        persistent_queue=None,  # Set after queue is created
    )

    persistent_queue = None
    task_dispatcher = None
    result_handler = None

    if agent_registry is not None and len(agent_registry.get_workers()) > 0:
        # Create PersistentQueue (uses task_queue from storage)
        persistent_queue = PersistentQueue(
            repository=storage.task_queue,
            bot_id="boss",
        )
        await persistent_queue.initialize()

        # Wire persistent_queue into BotManager
        bot_manager.set_persistent_queue(persistent_queue)

        # Create TaskDispatcher — fetches WorkerExecutors from BotManager dynamically
        task_dispatcher = TaskDispatcher(
            task_queue=persistent_queue,
            agent_registry=agent_registry,
            bot_manager=bot_manager,
            boss_chat_id=0,  # Set from first user message
        )

        # Wire task_dispatcher into BotManager so it's available in bot_data
        bot_manager.set_task_dispatcher(task_dispatcher)

        # Create ResultHandler and subscribe to events
        result_handler = ResultHandler(
            task_dispatcher=task_dispatcher,
            persistent_queue=persistent_queue,
            event_bus=event_bus,
        )
        result_handler.register()

        logger.info(
            "Boss-side worker components initialized",
            worker_count=len(agent_registry.get_workers()),
        )

    # Create a single ClaudeIntegration for the shared agent handler
    session_storage = SQLiteSessionStorage(storage.db_manager)
    session_manager = SessionManager(global_settings, session_storage)
    sdk_manager = ClaudeSDKManager(global_settings, security_validator=security_validator)
    claude_integration = ClaudeIntegration(
        config=global_settings,
        sdk_manager=sdk_manager,
        session_manager=session_manager,
    )

    # Agent handler — uses shared integration for non-bot-specific events
    agent_handler = AgentHandler(
        event_bus=event_bus,
        claude_integration=claude_integration,
        default_working_directory=global_settings.approved_directory,
        default_user_id=global_settings.allowed_users[0]
        if global_settings.allowed_users
        else 0,
    )
    agent_handler.register()

    logger.info(
        "Multi-bot application components created",
        bot_count=len(multi_config.bots),
    )

    return {
        "bot_manager": bot_manager,
        "storage": storage,
        "config": global_settings,
        "features": features,
        "event_bus": event_bus,
        "agent_handler": agent_handler,
        "auth_manager": auth_manager,
        "security_validator": security_validator,
        "rate_limiter": rate_limiter,
        "audit_logger": audit_logger,
        "claude_integration": claude_integration,
        "agent_registry": agent_registry,
        "persistent_queue": persistent_queue,
    }


async def run_application(app: Dict[str, Any]) -> None:
    """Run the application with graceful shutdown handling."""
    logger = structlog.get_logger()

    # Check for multi-bot mode
    if "bot_manager" in app:
        await _run_multi_bot_application(app)
    else:
        await _run_single_bot_application(app)


async def _run_single_bot_application(app: Dict[str, Any]) -> None:
    """Run the application in single-bot mode (original behavior)."""
    logger = structlog.get_logger()
    bot: ClaudeCodeBot = app["bot"]
    claude_integration: ClaudeIntegration = app["claude_integration"]
    storage: Storage = app["storage"]
    config: Settings = app["config"]
    features: FeatureFlags = app["features"]
    event_bus: EventBus = app["event_bus"]

    notification_service: Optional[NotificationService] = None
    scheduler: Optional[JobScheduler] = None
    project_threads_manager: Optional[ProjectThreadManager] = None

    # Set up signal handlers for graceful shutdown
    shutdown_event = asyncio.Event()

    def signal_handler(signum: int, frame: Any) -> None:
        logger.info("Shutdown signal received", signal=signum)
        shutdown_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        logger.info("Starting Claude Code Telegram Bot")

        # Initialize the bot first (creates the Telegram Application)
        await bot.initialize()

        if config.enable_project_threads:
            if not config.projects_config_path:
                raise ConfigurationError(
                    "Project thread mode enabled but required settings are missing"
                )
            registry = load_project_registry(
                config_path=config.projects_config_path,
                approved_directory=config.approved_directory,
            )
            project_threads_manager = ProjectThreadManager(
                registry=registry,
                repository=storage.project_threads,
                sync_action_interval_seconds=(
                    config.project_threads_sync_action_interval_seconds
                ),
            )

            bot.deps["project_registry"] = registry
            bot.deps["project_threads_manager"] = project_threads_manager

            if config.project_threads_mode == "group":
                if config.project_threads_chat_id is None:
                    raise ConfigurationError(
                        "Group thread mode requires PROJECT_THREADS_CHAT_ID"
                    )
                sync_result = await project_threads_manager.sync_topics(
                    bot.app.bot,
                    chat_id=config.project_threads_chat_id,
                )
                logger.info(
                    "Project thread startup sync complete",
                    mode=config.project_threads_mode,
                    chat_id=config.project_threads_chat_id,
                    created=sync_result.created,
                    reused=sync_result.reused,
                    renamed=sync_result.renamed,
                    failed=sync_result.failed,
                    deactivated=sync_result.deactivated,
                )

        # Now wire up components that need the Telegram Bot instance
        telegram_bot = bot.app.bot

        # Start event bus
        await event_bus.start()

        # Notification service
        notification_service = NotificationService(
            event_bus=event_bus,
            bot=telegram_bot,
            default_chat_ids=config.notification_chat_ids or [],
        )
        notification_service.register()
        await notification_service.start()

        # Collect concurrent tasks
        tasks = []

        # Bot task — use start() which handles its own initialization check
        bot_task = asyncio.create_task(bot.start())
        tasks.append(bot_task)

        # API server (if enabled)
        if features.api_server_enabled:
            from src.api.server import run_api_server

            api_task = asyncio.create_task(
                run_api_server(event_bus, config, storage.db_manager)
            )
            tasks.append(api_task)
            logger.info("API server enabled", port=config.api_server_port)

        # Scheduler (if enabled)
        if features.scheduler_enabled:
            scheduler = JobScheduler(
                event_bus=event_bus,
                db_manager=storage.db_manager,
                default_working_directory=config.approved_directory,
            )
            await scheduler.start()
            logger.info("Job scheduler enabled")

        # Shutdown task
        shutdown_task = asyncio.create_task(shutdown_event.wait())
        tasks.append(shutdown_task)

        # Wait for any task to complete or shutdown signal
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

        # Check completed tasks for exceptions
        for task in done:
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "Task failed",
                    task=task.get_name(),
                    error=str(exc),
                    error_type=type(exc).__name__,
                )

        # Cancel remaining tasks
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    except Exception as e:
        logger.error("Application error", error=str(e))
        raise
    finally:
        # Ordered shutdown: scheduler -> API -> notification -> bot -> claude -> storage
        logger.info("Shutting down application")

        try:
            if scheduler:
                await scheduler.stop()
            if notification_service:
                await notification_service.stop()
            await event_bus.stop()
            await bot.stop()
            await claude_integration.shutdown()
            await storage.close()
        except Exception as e:
            logger.error("Error during shutdown", error=str(e))

        logger.info("Application shutdown complete")


async def _run_multi_bot_application(app: Dict[str, Any]) -> None:
    """Run the application in multi-bot mode using BotManager."""
    logger = structlog.get_logger()

    from src.bot.manager import BotManager

    bot_manager: BotManager = app["bot_manager"]
    storage: Storage = app["storage"]
    config: Settings = app["config"]
    features: FeatureFlags = app["features"]
    event_bus: EventBus = app["event_bus"]
    security_validator: SecurityValidator = app["security_validator"]

    notification_service: Optional[NotificationService] = None
    scheduler: Optional[JobScheduler] = None

    # Set up signal handlers for graceful shutdown
    shutdown_event = asyncio.Event()

    def signal_handler(signum: int, frame: Any) -> None:
        logger.info("Shutdown signal received", signal=signum)
        shutdown_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        logger.info(
            "Starting multi-bot application",
            bot_count=len(bot_manager.multi_config.bots),
        )

        # Start event bus first
        await event_bus.start()

        # Start all bots via BotManager
        start_results = await bot_manager.start_all_bots(
            shared_bus=event_bus,
            shared_validator=security_validator,
        )

        # Log startup results
        success_count = sum(1 for _, ok in start_results if ok)
        logger.info(
            "Bot startup complete",
            total=len(start_results),
            success=success_count,
            failed=len(start_results) - success_count,
        )

        # Notification service (uses first bot's Telegram Bot instance)
        bot_ids = bot_manager.get_bot_ids()
        if bot_ids:
            first_bot = bot_manager.get_bot(bot_ids[0])
            if first_bot is not None and first_bot.app is not None:
                telegram_bot = first_bot.app.bot
                notification_service = NotificationService(
                    event_bus=event_bus,
                    bot=telegram_bot,
                    default_chat_ids=config.notification_chat_ids or [],
                )
                notification_service.register()
                await notification_service.start()

        # Collect concurrent tasks: all running bot tasks + api_server + scheduler + shutdown_event
        tasks = []

        # Add already-running bot tasks (started by bot_manager.start_all_bots)
        for bot_id in bot_manager.get_bot_ids():
            bot_task = bot_manager.get_bot_task(bot_id)
            if bot_task is not None:
                tasks.append(bot_task)

        # API server (if enabled)
        if features.api_server_enabled:
            from src.api.server import run_api_server

            api_task = asyncio.create_task(
                run_api_server(event_bus, config, storage.db_manager)
            )
            tasks.append(api_task)
            logger.info("API server enabled", port=config.api_server_port)

        # Scheduler (if enabled)
        if features.scheduler_enabled:
            scheduler = JobScheduler(
                event_bus=event_bus,
                db_manager=storage.db_manager,
                default_working_directory=config.approved_directory,
            )
            await scheduler.start()
            logger.info("Job scheduler enabled")

        # Shutdown task
        shutdown_task = asyncio.create_task(shutdown_event.wait())
        tasks.append(shutdown_task)

        # Wait for any task to complete or shutdown signal
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

        # Check completed tasks for exceptions
        for task in done:
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "Task failed",
                    task=task.get_name(),
                    error=str(exc),
                    error_type=type(exc).__name__,
                )

        # Cancel remaining tasks
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    except Exception as e:
        logger.error("Application error", error=str(e))
        raise
    finally:
        # Ordered shutdown: scheduler -> notification -> bots -> event_bus -> storage
        logger.info("Shutting down multi-bot application")

        try:
            if scheduler:
                await scheduler.stop()
            if notification_service:
                await notification_service.stop()

            # BotManager handles bot + per-bot Claude integration shutdown
            shared_services = {
                "claude_integration_factory": True,
                "storage": storage,
            }
            await bot_manager.shutdown(shared_services)

            await event_bus.stop()
            await storage.close()
        except Exception as e:
            logger.error("Error during shutdown", error=str(e))

        logger.info("Multi-bot application shutdown complete")


async def main() -> None:
    """Main application entry point."""
    args = parse_args()
    setup_logging(debug=args.debug)

    logger = structlog.get_logger()
    logger.info("Starting Claude Code Telegram Bot", version=__version__)

    try:
        # Load configuration
        from src.config import FeatureFlags, load_config

        config = load_config(config_file=args.config_file)
        features = FeatureFlags(config)

        logger.info(
            "Configuration loaded",
            environment="production" if config.is_production else "development",
            enabled_features=features.get_enabled_features(),
            debug=config.debug,
        )

        # Initialize bot and Claude integration
        app = await create_application(config)
        await run_application(app)

    except ConfigurationError as e:
        logger.error("Configuration error", error=str(e))
        sys.exit(1)
    except Exception as e:
        logger.exception("Unexpected error", error=str(e))
        sys.exit(1)


def run() -> None:
    """Synchronous entry point for setuptools."""
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nShutdown requested by user")
        sys.exit(0)


if __name__ == "__main__":
    run()
