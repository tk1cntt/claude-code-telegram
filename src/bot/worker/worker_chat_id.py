"""Worker chat ID resolution for TaskDispatcher health checks.

Discovers the private chat chat_id between Boss and a worker bot at startup
by calling the Telegram API get_me() on the worker bot instance.
"""

from typing import TYPE_CHECKING, Any, Optional

import structlog

if TYPE_CHECKING:
    from ..core import ClaudeCodeBot

logger = structlog.get_logger()


async def resolve_worker_chat_id(
    worker_bot_id: str,
    boss_bot: Any,  # ClaudeCodeBot instance for "boss"
) -> Optional[int]:
    """Resolve the private chat chat_id for a worker bot.

    Called during startup to populate worker_chat_ids for TaskDispatcher
    health checks. For private 1:1 chats between Boss and Worker, the
    chat_id equals the worker bot's own user ID (from get_me()).

    Args:
        worker_bot_id: The worker bot's identifier (e.g. "coder").
        boss_bot: The boss ClaudeCodeBot instance, used to access the
                  BotManager and resolve the worker bot instance.

    Returns:
        The chat_id for private Boss<->Worker chat, or None if the
        worker bot is unavailable.
    """
    # Get worker bot instance via the BotManager
    bot_manager = boss_bot.deps.get("bot_manager")
    if bot_manager is None:
        logger.error(
            "BotManager not available in boss_bot.deps",
            worker_bot_id=worker_bot_id,
        )
        return None

    worker_bot = bot_manager.get_bot(worker_bot_id)
    if worker_bot is None or worker_bot.app is None:
        logger.warning(
            "Worker bot not available for chat_id resolution",
            worker_bot_id=worker_bot_id,
        )
        return None

    try:
        me = await worker_bot.app.bot.get_me()
        chat_id = me.id
        logger.info(
            "Worker chat_id resolved",
            worker_bot_id=worker_bot_id,
            chat_id=chat_id,
        )
        return chat_id
    except Exception as e:
        logger.error(
            "Failed to resolve worker chat_id",
            worker_bot_id=worker_bot_id,
            error=str(e),
        )
        return None
