"""Message orchestrator — single entry point for all Telegram updates.

Routes messages based on agentic vs classic mode. In agentic mode, provides
a minimal conversational interface (3 commands, no inline keyboards). In
classic mode, delegates to existing full-featured handlers.
"""

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import structlog
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from ..claude.sdk_integration import StreamUpdate
from ..config.settings import Settings
from ..projects import PrivateTopicsUnavailableError
from .utils.draft_streamer import DraftStreamer, generate_draft_id
from .utils.html_format import escape_html
from .utils.image_extractor import (
    ImageAttachment,
    should_send_as_photo,
    validate_image_path,
)

logger = structlog.get_logger()

_MEDIA_TYPE_MAP = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}

# Patterns that look like secrets/credentials in CLI arguments
_SECRET_PATTERNS: List[re.Pattern[str]] = [
    # API keys / tokens (sk-ant-..., sk-..., ghp_..., gho_..., github_pat_..., xoxb-...)
    re.compile(
        r"(sk-ant-api\d*-[A-Za-z0-9_-]{10})[A-Za-z0-9_-]*"
        r"|(sk-[A-Za-z0-9_-]{20})[A-Za-z0-9_-]*"
        r"|(ghp_[A-Za-z0-9]{5})[A-Za-z0-9]*"
        r"|(gho_[A-Za-z0-9]{5})[A-Za-z0-9]*"
        r"|(github_pat_[A-Za-z0-9_]{5})[A-Za-z0-9_]*"
        r"|(xoxb-[A-Za-z0-9]{5})[A-Za-z0-9-]*"
    ),
    # AWS access keys
    re.compile(r"(AKIA[0-9A-Z]{4})[0-9A-Z]{12}"),
    # Generic long hex/base64 tokens after common flags/env patterns
    re.compile(
        r"((?:--token|--secret|--password|--api-key|--apikey|--auth)"
        r"[= ]+)['\"]?[A-Za-z0-9+/_.:-]{8,}['\"]?"
    ),
    # Inline env assignments like KEY=value
    re.compile(
        r"((?:TOKEN|SECRET|PASSWORD|API_KEY|APIKEY|AUTH_TOKEN|PRIVATE_KEY"
        r"|ACCESS_KEY|CLIENT_SECRET|WEBHOOK_SECRET)"
        r"=)['\"]?[^\s'\"]{8,}['\"]?"
    ),
    # Bearer / Basic auth headers
    re.compile(r"(Bearer )[A-Za-z0-9+/_.:-]{8,}" r"|(Basic )[A-Za-z0-9+/=]{8,}"),
    # Connection strings with credentials  user:pass@host
    re.compile(r"://([^:]+:)[^@]{4,}(@)"),
]


def _redact_secrets(text: str) -> str:
    """Replace likely secrets/credentials with redacted placeholders."""
    result = text
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub(
            lambda m: next((g + "***" for g in m.groups() if g is not None), "***"),
            result,
        )
    return result


# Tool name -> friendly emoji mapping for verbose output
_TOOL_ICONS: Dict[str, str] = {
    "Read": "\U0001f4d6",
    "Write": "\u270f\ufe0f",
    "Edit": "\u270f\ufe0f",
    "MultiEdit": "\u270f\ufe0f",
    "Bash": "\U0001f4bb",
    "Glob": "\U0001f50d",
    "Grep": "\U0001f50d",
    "LS": "\U0001f4c2",
    "Task": "\U0001f9e0",
    "TaskOutput": "\U0001f9e0",
    "WebFetch": "\U0001f310",
    "WebSearch": "\U0001f310",
    "NotebookRead": "\U0001f4d3",
    "NotebookEdit": "\U0001f4d3",
    "TodoRead": "\u2611\ufe0f",
    "TodoWrite": "\u2611\ufe0f",
}


def _tool_icon(name: str) -> str:
    """Return emoji for a tool, with a default wrench."""
    return _TOOL_ICONS.get(name, "\U0001f527")


@dataclass
class ActiveRequest:
    """Tracks an in-flight Claude request so it can be interrupted."""

    user_id: int
    interrupt_event: asyncio.Event = field(default_factory=asyncio.Event)
    interrupted: bool = False
    progress_msg: Any = None  # telegram Message object


class MessageOrchestrator:
    """Routes messages based on mode. Single entry point for all Telegram updates."""

    def __init__(self, settings: Settings, deps: Dict[str, Any]):
        self.settings = settings
        self.deps = deps
        self._active_requests: Dict[int, ActiveRequest] = {}
        self._known_commands: frozenset[str] = frozenset()

    def _inject_deps(self, handler: Callable) -> Callable:  # type: ignore[type-arg]
        """Wrap handler to inject dependencies into context.bot_data."""

        async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            for key, value in self.deps.items():
                context.bot_data[key] = value
            context.bot_data["settings"] = self.settings
            context.user_data.pop("_thread_context", None)

            is_sync_bypass = handler.__name__ == "sync_threads"
            is_start_bypass = handler.__name__ in {"start_command", "agentic_start"}
            message_thread_id = self._extract_message_thread_id(update)
            should_enforce = self.settings.enable_project_threads

            if should_enforce:
                if self.settings.project_threads_mode == "private":
                    should_enforce = not is_sync_bypass and not (
                        is_start_bypass and message_thread_id is None
                    )
                else:
                    should_enforce = not is_sync_bypass

            if should_enforce:
                allowed = await self._apply_thread_routing_context(update, context)
                if not allowed:
                    return

            try:
                await handler(update, context)
            finally:
                if should_enforce:
                    self._persist_thread_state(context)

        return wrapped

    async def _apply_thread_routing_context(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> bool:
        """Enforce strict project-thread routing and load thread-local state."""
        manager = context.bot_data.get("project_threads_manager")
        if manager is None:
            await self._reject_for_thread_mode(
                update,
                "❌ <b>Project Thread Mode Misconfigured</b>\n\n"
                "Thread manager is not initialized.",
            )
            return False

        chat = update.effective_chat
        message = update.effective_message
        if not chat or not message:
            return False

        if self.settings.project_threads_mode == "group":
            if chat.id != self.settings.project_threads_chat_id:
                await self._reject_for_thread_mode(
                    update,
                    manager.guidance_message(mode=self.settings.project_threads_mode),
                )
                return False
        else:
            if getattr(chat, "type", "") != "private":
                await self._reject_for_thread_mode(
                    update,
                    manager.guidance_message(mode=self.settings.project_threads_mode),
                )
                return False

        message_thread_id = self._extract_message_thread_id(update)
        if not message_thread_id:
            await self._reject_for_thread_mode(
                update,
                manager.guidance_message(mode=self.settings.project_threads_mode),
            )
            return False

        project = await manager.resolve_project(chat.id, message_thread_id)
        if not project:
            await self._reject_for_thread_mode(
                update,
                manager.guidance_message(mode=self.settings.project_threads_mode),
            )
            return False

        state_key = f"{chat.id}:{message_thread_id}"
        thread_states = context.user_data.setdefault("thread_state", {})
        state = thread_states.get(state_key, {})

        project_root = project.absolute_path
        current_dir_raw = state.get("current_directory")
        current_dir = (
            Path(current_dir_raw).resolve() if current_dir_raw else project_root
        )
        if not self._is_within(current_dir, project_root) or not current_dir.is_dir():
            current_dir = project_root

        context.user_data["current_directory"] = current_dir
        context.user_data["claude_session_id"] = state.get("claude_session_id")
        context.user_data["_thread_context"] = {
            "chat_id": chat.id,
            "message_thread_id": message_thread_id,
            "state_key": state_key,
            "project_slug": project.slug,
            "project_root": str(project_root),
            "project_name": project.name,
        }
        return True

    def _persist_thread_state(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Persist compatibility keys back into per-thread state."""
        thread_context = context.user_data.get("_thread_context")
        if not thread_context:
            return

        project_root = Path(thread_context["project_root"])
        current_dir = context.user_data.get("current_directory", project_root)
        if not isinstance(current_dir, Path):
            current_dir = Path(str(current_dir))
        current_dir = current_dir.resolve()
        if not self._is_within(current_dir, project_root) or not current_dir.is_dir():
            current_dir = project_root

        thread_states = context.user_data.setdefault("thread_state", {})
        thread_states[thread_context["state_key"]] = {
            "current_directory": str(current_dir),
            "claude_session_id": context.user_data.get("claude_session_id"),
            "project_slug": thread_context["project_slug"],
        }

    @staticmethod
    def _is_within(path: Path, root: Path) -> bool:
        """Return True if path is within root."""
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    @staticmethod
    def _extract_message_thread_id(update: Update) -> Optional[int]:
        """Extract topic/thread id from update message for forum/direct topics."""
        message = update.effective_message
        if not message:
            return None
        message_thread_id = getattr(message, "message_thread_id", None)
        if isinstance(message_thread_id, int) and message_thread_id > 0:
            return message_thread_id
        dm_topic = getattr(message, "direct_messages_topic", None)
        topic_id = getattr(dm_topic, "topic_id", None) if dm_topic else None
        if isinstance(topic_id, int) and topic_id > 0:
            return topic_id
        # Telegram omits message_thread_id for the General topic in forum
        # supergroups; its canonical thread ID is 1.
        chat = update.effective_chat
        if chat and getattr(chat, "is_forum", False):
            return 1
        return None

    async def _reject_for_thread_mode(self, update: Update, message: str) -> None:
        """Send a guidance response when strict thread routing rejects an update."""
        query = update.callback_query
        if query:
            try:
                await query.answer()
            except Exception:
                pass
            if query.message:
                await query.message.reply_text(message, parse_mode="HTML")
            return

        if update.effective_message:
            await update.effective_message.reply_text(message, parse_mode="HTML")

    def register_handlers(self, app: Application) -> None:
        """Register handlers based on mode."""
        if self.settings.agentic_mode:
            self._register_agentic_handlers(app)
        else:
            self._register_classic_handlers(app)

    def _register_agentic_handlers(self, app: Application) -> None:
        """Register agentic handlers: commands + text/file/photo."""
        from .handlers import command

        # Commands
        handlers = [
            ("start", self.agentic_start),
            ("help", command.help_command),
            ("new", self.agentic_new),
            ("status", self.agentic_status),
            ("list_bots", self.agentic_list_bots),
            ("verbose", self.agentic_verbose),
            ("skills", self.agentic_skills_command),
            ("dispatch", self.agentic_dispatch_command),
            ("repo", self.agentic_repo),
            ("cd", command.change_directory),
            ("pwd", command.print_working_directory),
            ("projects", command.show_projects),
            ("export", command.export_session),
            ("actions", command.quick_actions),
            ("git", command.git_command),
            ("plan", command.plan_command),
            ("act", command.act_command),
            ("restart", command.restart_command),
        ]
        if self.settings.enable_project_threads:
            handlers.append(("sync_threads", command.sync_threads))

        # Derive known commands dynamically — avoids drift when new commands are added
        self._known_commands: frozenset[str] = frozenset(cmd for cmd, _ in handlers)

        for cmd, handler in handlers:
            app.add_handler(CommandHandler(cmd, self._inject_deps(handler)))

        # Task management commands (boss-side delegation)
        app.add_handler(
            CommandHandler("tasks", self._inject_deps(self.tasks_list_command))
        )
        app.add_handler(
            CommandHandler("task_status", self._inject_deps(self.task_status_command))
        )
        app.add_handler(
            CommandHandler("retry", self._inject_deps(self.retry_command))
        )
        app.add_handler(
            CommandHandler("cancel", self._inject_deps(self.cancel_command))
        )

        # Text messages -> Claude
        app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND & ~filters.ChatType.GROUPS,
                self._inject_deps(self.agentic_text),
            ),
            group=10,
        )

        # Unknown slash commands -> Claude (passthrough in agentic mode).
        # Registered commands are handled by CommandHandlers in group 0
        # (higher priority). This catches any /command not matched there
        # and forwards it to Claude, while skipping known commands to
        # avoid double-firing.
        app.add_handler(
            MessageHandler(
                filters.COMMAND,
                self._inject_deps(self._handle_unknown_command),
            ),
            group=10,
        )

        # File uploads -> Claude
        app.add_handler(
            MessageHandler(
                filters.Document.ALL, self._inject_deps(self.agentic_document)
            ),
            group=10,
        )

        # Photo uploads -> Claude
        app.add_handler(
            MessageHandler(filters.PHOTO, self._inject_deps(self.agentic_photo)),
            group=10,
        )

        # Voice messages -> transcribe -> Claude
        app.add_handler(
            MessageHandler(filters.VOICE, self._inject_deps(self.agentic_voice)),
            group=10,
        )

        # Group @mention handler — responds to @botname in groups from allowed users
        app.add_handler(
            MessageHandler(
                filters.ChatType.GROUPS
                & filters.Mention(self.settings.telegram_bot_username)
                & filters.TEXT,
                self._inject_deps(self.group_mention),
            ),
            group=10,
        )

        # Stop button callback (must be before cd: handler)
        app.add_handler(
            CallbackQueryHandler(
                self._inject_deps(self._handle_stop_callback),
                pattern=r"^stop:",
            )
        )

        # AskUserQuestion interactive callbacks (PreToolUse hook approach)
        from .features.interactive_questions import askq_callback, askq_catch_all, askq_other_text

        app.add_handler(
            CallbackQueryHandler(askq_callback, pattern=r"^askq:"),
            group=0,
        )

        # Catch typed text when there's a pending question — resolves the
        # Future so the hook can continue. Runs before agentic_text (group 10).
        app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                askq_catch_all,
            ),
            group=1,
        )

        # "Other..." free-text capture — runs before agentic_text (group 10).
        # Raises ApplicationHandlerStop when it consumes the message, so the
        # agentic_text handler in group 10 does not also process it.
        app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                askq_other_text,
            ),
            group=5,
        )

        # Only cd: callbacks (for project selection), scoped by pattern
        app.add_handler(
            CallbackQueryHandler(
                self._inject_deps(self._agentic_callback),
                pattern=r"^cd:",
            )
        )

        # Task status callbacks (retry, cancel, details from failure notifications)
        app.add_handler(
            CallbackQueryHandler(
                self._inject_deps(self._handle_status_callback),
                pattern=r"^status_(retry|cancel|details):",
            )
        )

        # Skill routing callbacks (skill_queue, skill_cancel)
        app.add_handler(
            CallbackQueryHandler(
                self._inject_deps(self.skill_callback_handler),
                pattern=r"^skill_(queue|cancel):",
            )
        )

        logger.info("Agentic handlers registered")

    def _register_classic_handlers(self, app: Application) -> None:
        """Register full classic handler set (moved from core.py)."""
        from .handlers import callback, command, message

        handlers = [
            ("start", command.start_command),
            ("help", command.help_command),
            ("new", command.new_session),
            ("continue", command.continue_session),
            ("end", command.end_session),
            ("ls", command.list_files),
            ("cd", command.change_directory),
            ("pwd", command.print_working_directory),
            ("projects", command.show_projects),
            ("status", command.session_status),
            ("list_bots", command.list_bots_command),
            ("export", command.export_session),
            ("actions", command.quick_actions),
            ("git", command.git_command),
            ("restart", command.restart_command),
            ("plan", command.plan_command),
            ("act", command.act_command),
        ]
        if self.settings.enable_project_threads:
            handlers.append(("sync_threads", command.sync_threads))

        for cmd, handler in handlers:
            app.add_handler(CommandHandler(cmd, self._inject_deps(handler)))

        app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                self._inject_deps(message.handle_text_message),
            ),
            group=10,
        )
        app.add_handler(
            MessageHandler(
                filters.Document.ALL, self._inject_deps(message.handle_document)
            ),
            group=10,
        )
        app.add_handler(
            MessageHandler(filters.PHOTO, self._inject_deps(message.handle_photo)),
            group=10,
        )
        app.add_handler(
            MessageHandler(filters.VOICE, self._inject_deps(message.handle_voice)),
            group=10,
        )
        app.add_handler(
            CallbackQueryHandler(self._inject_deps(callback.handle_callback_query))
        )

        logger.info("Classic handlers registered (13 commands + full handler set)")

    async def get_bot_commands(self) -> list:  # type: ignore[type-arg]
        """Return bot commands appropriate for current mode."""
        if self.settings.agentic_mode:
            commands = [
                BotCommand("start", "Start the bot"),
                BotCommand("help", "Show available commands"),
                BotCommand("new", "Start a fresh session"),
                BotCommand("status", "Show session status"),
                BotCommand("list_bots", "List all bots and their status"),
                BotCommand("verbose", "Set output verbosity (0/1/2)"),
                BotCommand("repo", "List repos / switch workspace"),
                BotCommand("cd", "Change directory"),
                BotCommand("pwd", "Show current directory"),
                BotCommand("projects", "Show all projects"),
                BotCommand("export", "Export current session"),
                BotCommand("actions", "Show quick actions"),
                BotCommand("git", "Git repository commands"),
                BotCommand("plan", "Enter plan mode (think only, no tools)"),
                BotCommand("act", "Exit plan mode (execute tools normally)"),
                BotCommand("restart", "Restart the bot"),
                BotCommand("tasks", "List delegated tasks"),
                BotCommand("task_status", "Check task status by ID"),
                BotCommand("retry", "Retry a failed task"),
                BotCommand("cancel", "Cancel an active task"),
                # Vault commands (forwarded to Claude via _handle_unknown_command)
                BotCommand("today", "Morning briefing and daily plan"),
                BotCommand("closeday", "End of day review and reflection"),
                BotCommand("capture", "Quick capture a thought"),
                BotCommand("schedule", "Plan your week"),
                BotCommand("context", "Load context for a topic"),
            ]
            if self.settings.enable_project_threads:
                commands.append(BotCommand("sync_threads", "Sync project topics"))
            commands.append(BotCommand("dispatch", "Dispatch task with skill matching"))
            commands.append(BotCommand("skills", "Show available worker skills"))
            return commands
        else:
            commands = [
                BotCommand("start", "Start bot and show help"),
                BotCommand("help", "Show available commands"),
                BotCommand("new", "Clear context and start fresh session"),
                BotCommand("continue", "Explicitly continue last session"),
                BotCommand("end", "End current session and clear context"),
                BotCommand("ls", "List files in current directory"),
                BotCommand("cd", "Change directory (resumes project session)"),
                BotCommand("pwd", "Show current directory"),
                BotCommand("projects", "Show all projects"),
                BotCommand("status", "Show session status"),
                BotCommand("export", "Export current session"),
                BotCommand("actions", "Show quick actions"),
                BotCommand("git", "Git repository commands"),
                BotCommand("plan", "Enter plan mode (think only, no tools)"),
                BotCommand("act", "Exit plan mode (execute tools normally)"),
                BotCommand("restart", "Restart the bot"),
            ]
            if self.settings.enable_project_threads:
                commands.append(BotCommand("sync_threads", "Sync project topics"))
            return commands

    # --- Agentic handlers ---

    async def agentic_start(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Brief welcome, no buttons."""
        user = update.effective_user
        sync_line = ""
        if (
            self.settings.enable_project_threads
            and self.settings.project_threads_mode == "private"
        ):
            if (
                not update.effective_chat
                or getattr(update.effective_chat, "type", "") != "private"
            ):
                await update.message.reply_text(
                    "🚫 <b>Private Topics Mode</b>\n\n"
                    "Use this bot in a private chat and run <code>/start</code> there.",
                    parse_mode="HTML",
                )
                return
            manager = context.bot_data.get("project_threads_manager")
            if manager:
                try:
                    result = await manager.sync_topics(
                        context.bot,
                        chat_id=update.effective_chat.id,
                    )
                    sync_line = (
                        "\n\n🧵 Topics synced"
                        f" (created {result.created}, reused {result.reused})."
                    )
                except PrivateTopicsUnavailableError:
                    await update.message.reply_text(
                        manager.private_topics_unavailable_message(),
                        parse_mode="HTML",
                    )
                    return
                except Exception:
                    sync_line = "\n\n🧵 Topic sync failed. Run /sync_threads to retry."
        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        dir_display = f"<code>{current_dir}/</code>"

        safe_name = escape_html(user.first_name)
        await update.message.reply_text(
            f"Hi {safe_name}! I'm your AI coding assistant.\n"
            f"Just tell me what you need — I can read, write, and run code.\n\n"
            f"Working in: {dir_display}\n"
            f"Commands: /new (reset) · /status"
            f"{sync_line}",
            parse_mode="HTML",
        )

    async def agentic_new(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Reset session, one-line confirmation."""
        context.user_data["claude_session_id"] = None
        context.user_data["session_started"] = True
        context.user_data["force_new_session"] = True

        await update.message.reply_text("Session reset. What's next?")

    async def agentic_status(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Compact status with multi-bot awareness."""
        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        dir_display = str(current_dir)
        session_id = context.user_data.get("claude_session_id")
        session_status = "active" if session_id else "none"

        # Cost info
        cost_str = ""
        rate_limiter = context.bot_data.get("rate_limiter")
        if rate_limiter:
            try:
                user_status = rate_limiter.get_user_status(
                    update.effective_user.id,
                    bot_id=context.bot_data.get("bot_id", "default"),
                )
                cost_usage = user_status.get("cost_usage", {})
                current_cost = cost_usage.get("current", 0.0)
                cost_str = f" · Cost: ${current_cost:.2f}"
            except Exception:
                pass

        # Multi-bot status
        bot_manager = context.bot_data.get("bot_manager")
        bot_info = ""
        if bot_manager and bot_manager.is_multi_bot:
            current_bot_id = context.bot_data.get("bot_id", "default")
            health = bot_manager.get_bot(current_bot_id)
            health_status = "running" if health else "unknown"
            summary = bot_manager.get_health_summary()
            bot_info = f"\n🤖 Current bot: <code>{escape_html(current_bot_id)}</code> ({health_status})\n\n{escape_html(summary)}"

            # Per-bot session counts
            storage = context.bot_data.get("storage")
            if storage:
                try:
                    session_counts = await storage.get_session_count_per_bot()
                    if session_counts:
                        bot_info += "\n\n📊 Sessions per bot:"
                        for bid, count in session_counts.items():
                            marker = " ←" if bid == current_bot_id else ""
                            bot_info += (
                                f"\n  <code>{escape_html(bid)}</code>: {count}{marker}"
                            )
                except Exception:
                    pass
        else:
            # Single-bot: append session count if available
            storage = context.bot_data.get("storage")
            if storage:
                try:
                    session_count = await storage.get_session_count()
                    bot_info = f"\n📊 Sessions: {session_count}"
                except Exception:
                    pass

        await update.message.reply_text(
            f"📂 {dir_display} · Session: {session_status}{cost_str}{bot_info}"
        )

    async def agentic_list_bots(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """List all bots and their health status."""
        user_id = update.effective_user.id
        chat_id = update.effective_chat.id if update.effective_chat else 0
        bot_id = context.bot_data.get("bot_id", "default")

        bot_manager = context.bot_data.get("bot_manager")
        if not bot_manager:
            await update.message.reply_text(
                "Single-bot mode — only one bot configured."
            )
            audit_logger = context.bot_data.get("audit_logger")
            if audit_logger:
                await audit_logger.log_command(
                    user_id=user_id,
                    command="list_bots",
                    args=[],
                    success=True,
                    bot_id=bot_id,
                )
            return

        summary = bot_manager.get_health_summary()
        await update.message.reply_text(
            f"<b>Bot Status</b>\n\n{escape_html(summary)}",
            parse_mode="HTML",
        )

        audit_logger = context.bot_data.get("audit_logger")
        if audit_logger:
            await audit_logger.log_command(
                user_id=user_id,
                command="list_bots",
                args=[],
                success=True,
                bot_id=bot_id,
            )

    async def _agentic_skills_legacy(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """List available Claude Code skills (global + project-local)."""
        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )

        skill_sources = [
            ("Global", Path.home() / ".claude" / "skills"),
            ("Project", Path(current_dir) / ".claude" / "skills"),
        ]

        lines = ["🛠️ <b>Available Claude Code Skills</b>", ""]
        found_any = False

        for label, skill_dir in skill_sources:
            if skill_dir.is_dir():
                skills = sorted(skill_dir.glob("*.md"))
                if skills:
                    found_any = True
                    lines.append(f"<b>{label} skills</b> ({skill_dir})")
                    for sf in skills:
                        # First line of file as description
                        try:
                            first_line = (
                                sf.read_text(encoding="utf-8")
                                .strip()
                                .split("\n")[0]
                                .lstrip("#")
                                .strip()
                            )
                        except Exception:
                            first_line = ""
                        lines.append(f"  • <code>{sf.stem}</code> — {first_line}")
                    lines.append("")

        if not found_any:
            lines.append("No skills found.")
            lines.append(
                "Create skill files in <code>~/.claude/skills/</code> "
                "or <code>.claude/skills/</code> in your project."
            )
        else:
            lines.append("💡 <i>Skills are auto-loaded by Claude Code CLI.</i>")

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def agentic_dispatch_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Dispatch a task with automatic skill matching.

        Usage: /dispatch <task description>
        Creates a QueuedTask and routes through _dispatch_multi_skill.
        """
        user_id = update.effective_user.id if update.effective_user else 0
        chat_id = update.effective_chat.id if update.effective_chat else 0
        bot_id = context.bot_data.get("bot_id", "default")

        # Extract description (everything after /dispatch)
        full_text = update.message.text or ""
        parts = full_text.split(None, 1)
        if len(parts) < 2 or not parts[1].strip():
            await update.message.reply_text(
                "Usage: <code>/dispatch &lt;task description&gt;</code>",
                parse_mode="HTML",
            )
            return

        description = parts[1].strip()

        # Create QueuedTask
        from src.boss.task_queue import QueuedTask, TaskPriority

        task_id = f"dispatch_{uuid.uuid4().hex[:8]}"
        task = QueuedTask(
            task_id=task_id,
            type="user_dispatch",
            description=description,
            skill_required="any",
            priority=TaskPriority.NORMAL,
            timeout_seconds=7200,
            callback_chat_id=chat_id,
            metadata={"source": "dispatch_command"},
        )

        # Dispatch via TaskDispatcher
        task_dispatcher = context.bot_data.get("task_dispatcher")
        if not task_dispatcher:
            await update.message.reply_text(
                "Task dispatcher is not available."
            )
            return

        try:
            await task_dispatcher._dispatch_multi_skill(task)
            await update.message.reply_text(
                f"\U0001f680 Dispatching task: <code>{task_id}</code>",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error("Dispatch command failed", error=str(e))
            await update.message.reply_text(
                f"Failed to dispatch task: {escape_html(str(e))}",
                parse_mode="HTML",
            )

        audit_logger = context.bot_data.get("audit_logger")
        if audit_logger:
            await audit_logger.log_command(
                user_id=user_id,
                command="dispatch",
                args=[description],
                success=True,
                bot_id=bot_id,
            )

    async def agentic_skills_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Show all worker agents with their skills, descriptions, and capacity.

        REPLACES the old agentic_skills method that showed Claude Code skill files.
        Per D-20, /skills shows worker skills from AgentRegistry.
        """
        agent_registry = context.bot_data.get("agent_registry")
        task_dispatcher = context.bot_data.get("task_dispatcher")

        if not agent_registry:
            await update.message.reply_text("Agent registry is not available.")
            return

        workers = agent_registry.get_workers()
        if not workers:
            await update.message.reply_text("No worker agents configured.")
            return

        lines = ["\U0001f916 <b>Available Workers</b>", ""]

        for agent_id, profile in workers.items():
            lines.append(f"<b>{escape_html(agent_id)}</b>")
            skills_str = ", ".join(escape_html(s) for s in profile.skills)
            lines.append(f"  Skills: {skills_str}")
            lines.append(f"  Description: {escape_html(profile.description)}")
            lines.append(f"  Max concurrent: {profile.max_concurrent_tasks}")

            # Active task count (approximate)
            active = 0
            if task_dispatcher:
                try:
                    active = task_dispatcher._queue.active_count()
                except Exception:
                    active = 0
            lines.append(f"  Active: {active}")
            lines.append("")

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def skill_callback_handler(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle inline keyboard callbacks for skill routing fallback.

        Callback data format:
        - skill_queue:{task_id} -> re-enqueue task with status queued_no_worker
        - skill_cancel:{task_id} -> mark task as failed with reason no_matching_worker
        """
        query = update.callback_query
        if not query or not query.data:
            return

        await query.answer()

        # Parse callback data
        parts = query.data.split(":", 1)
        if len(parts) != 2:
            logger.warning("Invalid skill callback format", callback_data=query.data)
            return

        prefix, task_id = parts
        task_dispatcher = context.bot_data.get("task_dispatcher")

        if not task_dispatcher:
            await query.message.edit_text("Task dispatcher is not available.")
            return

        if prefix == "skill_queue":
            success = await task_dispatcher.handle_skill_queue_callback(task_id)
            if success:
                await query.message.edit_text(
                    "\U0001f4cb Task queued. Will be dispatched when a matching "
                    "worker becomes available."
                )
            else:
                await query.message.edit_text(
                    "\u26a0\ufe0f Task not found in queue."
                )
        elif prefix == "skill_cancel":
            success = await task_dispatcher.handle_skill_cancel_callback(task_id)
            if success:
                await query.message.edit_text(
                    "\u274c Task cancelled: no matching worker available."
                )
            else:
                await query.message.edit_text(
                    "\u26a0\ufe0f Task not found in queue."
                )
        else:
            logger.warning("Unknown skill callback prefix", prefix=prefix)

    def _get_verbose_level(self, context: ContextTypes.DEFAULT_TYPE) -> int:
        """Return effective verbose level: per-user override or global default."""
        user_override = context.user_data.get("verbose_level")
        if user_override is not None:
            return int(user_override)
        return self.settings.verbose_level

    async def agentic_verbose(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Set output verbosity: /verbose [0|1|2]."""
        args = update.message.text.split()[1:] if update.message.text else []
        if not args:
            current = self._get_verbose_level(context)
            labels = {0: "quiet", 1: "normal", 2: "detailed"}
            await update.message.reply_text(
                f"Verbosity: <b>{current}</b> ({labels.get(current, '?')})\n\n"
                "Usage: <code>/verbose 0|1|2</code>\n"
                "  0 = quiet (final response only)\n"
                "  1 = normal (tools + reasoning)\n"
                "  2 = detailed (tools with inputs + reasoning)",
                parse_mode="HTML",
            )
            return

        try:
            level = int(args[0])
            if level not in (0, 1, 2):
                raise ValueError
        except ValueError:
            await update.message.reply_text(
                "Please use: /verbose 0, /verbose 1, or /verbose 2"
            )
            return

        context.user_data["verbose_level"] = level
        labels = {0: "quiet", 1: "normal", 2: "detailed"}
        await update.message.reply_text(
            f"Verbosity set to <b>{level}</b> ({labels[level]})",
            parse_mode="HTML",
        )

    def _format_verbose_progress(
        self,
        activity_log: List[Dict[str, Any]],
        verbose_level: int,
        start_time: float,
    ) -> str:
        """Build the progress message text based on activity so far."""
        if not activity_log:
            return "Working..."

        elapsed = time.time() - start_time
        lines: List[str] = [f"Working... ({elapsed:.0f}s)\n"]

        for entry in activity_log[-15:]:  # Show last 15 entries max
            kind = entry.get("kind", "tool")
            if kind == "text":
                # Claude's intermediate reasoning/commentary/thinking
                snippet = entry.get("detail", "")
                if verbose_level >= 2:
                    # Level 2: show full multi-line reasoning (up to 300 chars)
                    # Split lines and indent for readability
                    reasoning_lines = snippet.split("\n")
                    lines.append("\U0001f4ac " + "\n     ".join(reasoning_lines))
                else:
                    # Level 1: first 2 lines of reasoning
                    reasoning_lines = snippet.split("\n")
                    display = reasoning_lines[0][:120]
                    if len(reasoning_lines) > 1 and reasoning_lines[1].strip():
                        display += f"\n     {reasoning_lines[1][:100]}"
                    lines.append(f"\U0001f4ac {display}")
            else:
                # Tool call
                icon = _tool_icon(entry["name"])
                if verbose_level >= 2 and entry.get("detail"):
                    lines.append(f"{icon} {entry['name']}: {entry['detail']}")
                else:
                    lines.append(f"{icon} {entry['name']}")

        if len(activity_log) > 15:
            lines.insert(1, f"... ({len(activity_log) - 15} earlier entries)\n")

        return "\n".join(lines)

    @staticmethod
    def _summarize_tool_input(tool_name: str, tool_input: Dict[str, Any]) -> str:
        """Return a short summary of tool input for verbose level 2."""
        if not tool_input:
            return ""
        if tool_name in ("Read", "Write", "Edit", "MultiEdit"):
            path = tool_input.get("file_path") or tool_input.get("path", "")
            if path:
                # Show just the filename, not the full path
                return path.rsplit("/", 1)[-1]
        if tool_name in ("Glob", "Grep"):
            pattern = tool_input.get("pattern", "")
            if pattern:
                return pattern[:60]
        if tool_name == "Bash":
            cmd = tool_input.get("command", "")
            if cmd:
                return _redact_secrets(cmd[:100])[:80]
        if tool_name in ("WebFetch", "WebSearch"):
            return (tool_input.get("url", "") or tool_input.get("query", ""))[:60]
        if tool_name == "Task":
            desc = tool_input.get("description", "")
            if desc:
                return desc[:60]
        # Generic: show first key's value
        for v in tool_input.values():
            if isinstance(v, str) and v:
                return v[:60]
        return ""

    @staticmethod
    def _start_typing_heartbeat(
        chat: Any,
        interval: float = 2.0,
    ) -> "asyncio.Task[None]":
        """Start a background typing indicator task.

        Sends typing every *interval* seconds, independently of
        stream events. Cancel the returned task in a ``finally``
        block.
        """

        async def _heartbeat() -> None:
            try:
                while True:
                    await asyncio.sleep(interval)
                    try:
                        await chat.send_action("typing")
                    except Exception:
                        pass
            except asyncio.CancelledError:
                pass

        return asyncio.create_task(_heartbeat())

    def _make_stream_callback(
        self,
        verbose_level: int,
        progress_msg: Any,
        tool_log: List[Dict[str, Any]],
        start_time: float,
        reply_markup: Optional[InlineKeyboardMarkup] = None,
        mcp_images: Optional[List[ImageAttachment]] = None,
        approved_directory: Optional[Path] = None,
        draft_streamer: Optional[DraftStreamer] = None,
        interrupt_event: Optional[asyncio.Event] = None,
        update: Optional[Any] = None,
        context: Optional[Any] = None,
    ) -> Optional[Callable[[StreamUpdate], Any]]:
        """Create a stream callback for verbose progress updates.

        When *mcp_images* is provided, the callback also intercepts
        ``send_image_to_user`` tool calls and collects validated
        :class:`ImageAttachment` objects for later Telegram delivery.

        When *draft_streamer* is provided, tool activity and assistant
        text are streamed to the user in real time via
        ``sendMessageDraft``.

        Returns None when verbose_level is 0 **and** no MCP image
        collection or draft streaming is requested.
        Typing indicators are handled by a separate heartbeat task.
        """
        need_mcp_intercept = mcp_images is not None and approved_directory is not None

        if verbose_level == 0 and not need_mcp_intercept and draft_streamer is None:
            return None

        last_edit_time = [0.0]  # mutable container for closure

        async def _on_stream(update_obj: StreamUpdate) -> None:
            # Stop all streaming activity after interrupt
            if interrupt_event is not None and interrupt_event.is_set():
                return

            # Intercept send_image_to_user MCP tool calls.
            # The SDK namespaces MCP tools as "mcp__<server>__<tool>",
            # so match both the bare name and the namespaced variant.
            if update_obj.tool_calls and need_mcp_intercept:
                for tc in update_obj.tool_calls:
                    tc_name = tc.get("name", "")
                    if tc_name == "send_image_to_user" or tc_name.endswith(
                        "__send_image_to_user"
                    ):
                        tc_input = tc.get("input", {})
                        file_path = tc_input.get("file_path", "")
                        caption = tc_input.get("caption", "")
                        img = validate_image_path(
                            file_path, approved_directory, caption
                        )
                        if img:
                            mcp_images.append(img)

            # Capture tool calls
            if update_obj.tool_calls:
                for tc in update_obj.tool_calls:
                    name = tc.get("name", "unknown")
                    detail = self._summarize_tool_input(name, tc.get("input", {}))
                    if verbose_level >= 1:
                        tool_log.append(
                            {"kind": "tool", "name": name, "detail": detail}
                        )
                    if draft_streamer:
                        icon = _tool_icon(name)
                        line = (
                            f"{icon} {name}: {detail}" if detail else f"{icon} {name}"
                        )
                        await draft_streamer.append_tool(line)

            # Capture assistant text (reasoning / commentary / thinking)
            if update_obj.type == "assistant" and update_obj.content:
                text = update_obj.content.strip()
                if text:
                    if verbose_level == 2:
                        full_text = text
                        tool_log.append({"kind": "text", "detail": full_text})
                    if verbose_level == 1:
                        # Store full content (truncated at 300 chars) so
                        # multi-line reasoning / thinking is visible in the
                        # progress message instead of just the first line.
                        full_text = text[:300]
                        tool_log.append({"kind": "text", "detail": full_text})
                    if draft_streamer:
                        # Draft streaming: show first 2 lines for brevity
                        snippet = text[:200]
                        await draft_streamer.append_tool(f"\U0001f4ac {snippet}")

            # Stream text to user via draft (prefer token deltas;
            # skip full assistant messages to avoid double-appending)
            if draft_streamer and update_obj.content:
                if update_obj.type == "stream_delta":
                    await draft_streamer.append_text(update_obj.content)

            # Throttle progress message edits to avoid Telegram rate limits
            if not draft_streamer and verbose_level >= 1:
                now = time.time()
                if (now - last_edit_time[0]) >= 2.0 and tool_log:
                    last_edit_time[0] = now
                    new_text = self._format_verbose_progress(
                        tool_log, verbose_level, start_time
                    )
                    try:
                        await progress_msg.edit_text(
                            new_text, reply_markup=reply_markup
                        )
                    except Exception:
                        pass

        return _on_stream

    async def _send_images(
        self,
        update: Update,
        images: List[ImageAttachment],
        reply_to_message_id: Optional[int] = None,
        caption: Optional[str] = None,
        caption_parse_mode: Optional[str] = None,
    ) -> bool:
        """Send extracted images as a media group (album) or documents.

        If *caption* is provided and fits (≤1024 chars), it is attached to the
        photo / first album item so text + images appear as one message.

        Returns True if the caption was successfully embedded in the photo message.
        """
        photos: List[ImageAttachment] = []
        documents: List[ImageAttachment] = []
        for img in images:
            if should_send_as_photo(img.path):
                photos.append(img)
            else:
                documents.append(img)

        # Telegram caption limit
        use_caption = bool(
            caption and len(caption) <= 1024 and photos and not documents
        )
        caption_sent = False

        # Send raster photos as a single album (Telegram groups 2-10 items)
        if photos:
            try:
                if len(photos) == 1:
                    with open(photos[0].path, "rb") as f:
                        await update.message.reply_photo(
                            photo=f,
                            reply_to_message_id=reply_to_message_id,
                            caption=caption if use_caption else None,
                            parse_mode=caption_parse_mode if use_caption else None,
                        )
                    caption_sent = use_caption
                else:
                    media = []
                    file_handles = []
                    for idx, img in enumerate(photos[:10]):
                        fh = open(img.path, "rb")  # noqa: SIM115
                        file_handles.append(fh)
                        media.append(
                            InputMediaPhoto(
                                media=fh,
                                caption=caption if use_caption and idx == 0 else None,
                                parse_mode=(
                                    caption_parse_mode
                                    if use_caption and idx == 0
                                    else None
                                ),
                            )
                        )
                    try:
                        await update.message.chat.send_media_group(
                            media=media,
                            reply_to_message_id=reply_to_message_id,
                        )
                        caption_sent = use_caption
                    finally:
                        for fh in file_handles:
                            fh.close()
            except Exception as e:
                logger.warning("Failed to send photo album", error=str(e))

        # Send SVGs / large files as documents (one by one — can't mix in album)
        for img in documents:
            try:
                with open(img.path, "rb") as f:
                    await update.message.reply_document(
                        document=f,
                        filename=img.path.name,
                        reply_to_message_id=reply_to_message_id,
                    )
                await asyncio.sleep(0.5)
            except Exception as e:
                logger.warning(
                    "Failed to send document image",
                    path=str(img.path),
                    error=str(e),
                )

        return caption_sent

    async def agentic_text(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Direct Claude passthrough. Simple progress. No suggestions."""
        user_id = update.effective_user.id
        message_text = update.message.text

        logger.info(
            "Agentic text message",
            user_id=user_id,
            message_length=len(message_text),
        )

        # Rate limit check
        rate_limiter = context.bot_data.get("rate_limiter")
        if rate_limiter:
            allowed, limit_message = await rate_limiter.check_rate_limit(user_id, 0.001)
            if not allowed:
                await update.message.reply_text(f"⏱️ {limit_message}")
                return

        chat = update.message.chat
        await chat.send_action("typing")

        verbose_level = self._get_verbose_level(context)

        # Create Stop button and interrupt event
        interrupt_event = asyncio.Event()
        stop_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Stop", callback_data=f"stop:{user_id}")]]
        )
        progress_msg = await update.message.reply_text(
            "Working...", reply_markup=stop_kb
        )

        # Register active request for stop callback
        active_request = ActiveRequest(
            user_id=user_id,
            interrupt_event=interrupt_event,
            progress_msg=progress_msg,
        )
        self._active_requests[user_id] = active_request

        claude_integration = context.bot_data.get("claude_integration")
        if not claude_integration:
            self._active_requests.pop(user_id, None)
            await progress_msg.edit_text(
                "Claude integration not available. Check configuration.",
                reply_markup=None,
            )
            return

        # Register custom tools if enabled
        if self.settings.enable_custom_tools:
            claude_integration.sdk_manager.register_custom_tools(
                bot=context.bot,
                chat_id=chat.id,
                message_thread_id=message_thread_id,
            )

        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        session_id = context.user_data.get("claude_session_id")

        # Check if /new was used — skip auto-resume for this first message.
        # Flag is only cleared after a successful run so retries keep the intent.
        force_new = bool(context.user_data.get("force_new_session"))

        # --- Verbose progress tracking via stream callback ---
        tool_log: List[Dict[str, Any]] = []
        start_time = time.time()
        mcp_images: List[ImageAttachment] = []

        # Stream drafts (private chats only)
        draft_streamer: Optional[DraftStreamer] = None
        if self.settings.enable_stream_drafts and chat.type == "private":
            draft_streamer = DraftStreamer(
                bot=context.bot,
                chat_id=chat.id,
                draft_id=generate_draft_id(),
                message_thread_id=update.message.message_thread_id,
                throttle_interval=self.settings.stream_draft_interval,
            )

        on_stream = self._make_stream_callback(
            verbose_level,
            progress_msg,
            tool_log,
            start_time,
            reply_markup=stop_kb,
            mcp_images=mcp_images,
            approved_directory=self.settings.approved_directory,
            draft_streamer=draft_streamer,
            interrupt_event=interrupt_event,
            update=update,
            context=context,
        )

        # Register custom tools if enabled
        if self.settings.enable_custom_tools:
            claude_integration.sdk_manager.register_custom_tools(
                bot=context.bot,
                chat_id=chat.id,
                message_thread_id=self._extract_thread_id(update),
            )

        # Build delegate_task PreToolUse hook for non-blocking worker delegation
        persistent_queue = context.bot_data.get("persistent_queue")
        agent_registry = context.bot_data.get("agent_registry")
        logger.info(
            "delegate_task wiring check",
            persistent_queue=persistent_queue is not None,
            agent_registry=agent_registry is not None,
            worker_count=len(agent_registry.get_workers()) if agent_registry else 0,
        )
        delegate_hook = self._build_delegate_task_hook(
            persistent_queue, agent_registry, chat.id
        )
        logger.info("delegate_hook_built", hook=delegate_hook is not None)

        # Independent typing heartbeat — stays alive even with no stream events
        heartbeat = self._start_typing_heartbeat(chat)

        # Check plan mode
        plan_mode = bool(context.user_data.get("plan_mode"))

        success = True
        try:
            tg_ctx = {
                "bot": context.bot,
                "chat_id": chat.id,
                "user_id": user_id,
                "thread_id": getattr(update.message, "message_thread_id", None)
                if update.message
                else None,
            }
            claude_response = await claude_integration.run_command(
                prompt=message_text,
                working_directory=current_dir,
                user_id=user_id,
                session_id=session_id,
                on_stream=on_stream,
                force_new=force_new,
                interrupt_event=interrupt_event,
                plan_mode=plan_mode,
                telegram_context=tg_ctx,
                delegate_task_hook=delegate_hook,
            )

            # New session created successfully — clear the one-shot flag
            if force_new:
                context.user_data["force_new_session"] = False

            context.user_data["claude_session_id"] = claude_response.session_id

            # Track directory changes
            from .handlers.message import _update_working_directory_from_claude_response

            _update_working_directory_from_claude_response(
                claude_response, context, self.settings, user_id
            )

            # Store interaction
            storage = context.bot_data.get("storage")
            if storage:
                try:
                    await storage.save_claude_interaction(
                        user_id=user_id,
                        session_id=claude_response.session_id,
                        prompt=message_text,
                        response=claude_response,
                        ip_address=None,
                    )
                except Exception as e:
                    logger.warning("Failed to log interaction", error=str(e))

            # Format response (no reply_markup — strip keyboards)
            from .utils.formatting import ResponseFormatter

            formatter = ResponseFormatter(self.settings)

            response_content = claude_response.content
            if claude_response.interrupted:
                response_content = (
                    response_content or ""
                ) + "\n\n_(Interrupted by user)_"

            formatted_messages = formatter.format_claude_response(response_content)

        except Exception as e:
            success = False
            logger.error("Claude integration failed", error=str(e), user_id=user_id)
            from .handlers.message import _format_error_message
            from .utils.formatting import FormattedMessage

            formatted_messages = [
                FormattedMessage(_format_error_message(e), parse_mode="HTML")
            ]
        finally:
            heartbeat.cancel()
            self._active_requests.pop(user_id, None)
            if draft_streamer:
                try:
                    await draft_streamer.flush()
                except Exception:
                    logger.debug("Draft flush failed in finally block", user_id=user_id)

        try:
            await progress_msg.delete()
        except Exception:
            logger.debug("Failed to delete progress message, ignoring")

        # Use MCP-collected images (from send_image_to_user tool calls)
        images: List[ImageAttachment] = mcp_images

        # Try to combine text + images in one message when possible
        caption_sent = False
        if images and len(formatted_messages) == 1:
            msg = formatted_messages[0]
            if msg.text and len(msg.text) <= 1024:
                try:
                    caption_sent = await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                        caption=msg.text,
                        caption_parse_mode=msg.parse_mode,
                    )
                except Exception as img_err:
                    logger.warning("Image+caption send failed", error=str(img_err))

        # Send text messages (skip if caption was already embedded in photos)
        if not caption_sent:
            for i, message in enumerate(formatted_messages):
                if not message.text or not message.text.strip():
                    continue
                try:
                    await update.message.reply_text(
                        message.text,
                        parse_mode=message.parse_mode,
                        reply_markup=None,  # No keyboards in agentic mode
                        reply_to_message_id=(
                            update.message.message_id if i == 0 else None
                        ),
                    )
                    if i < len(formatted_messages) - 1:
                        await asyncio.sleep(0.5)
                except Exception as send_err:
                    logger.warning(
                        "Failed to send HTML response, retrying as plain text",
                        error=str(send_err),
                        message_index=i,
                    )
                    try:
                        await update.message.reply_text(
                            message.text,
                            reply_markup=None,
                            reply_to_message_id=(
                                update.message.message_id if i == 0 else None
                            ),
                        )
                    except Exception as plain_err:
                        await update.message.reply_text(
                            f"Failed to deliver response "
                            f"(Telegram error: {str(plain_err)[:150]}). "
                            f"Please try again.",
                            reply_to_message_id=(
                                update.message.message_id if i == 0 else None
                            ),
                        )

            # Send images separately if caption wasn't used
            if images:
                try:
                    await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                    )
                except Exception as img_err:
                    logger.warning("Image send failed", error=str(img_err))

        # Audit log
        audit_logger = context.bot_data.get("audit_logger")
        if audit_logger:
            await audit_logger.log_command(
                user_id=user_id,
                command="text_message",
                args=[message_text[:100]],
                success=success,
                bot_id=context.bot_data.get("bot_id", "default"),
            )

    async def agentic_document(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Process file upload -> Claude, minimal chrome."""
        user_id = update.effective_user.id
        document = update.message.document

        logger.info(
            "Agentic document upload",
            user_id=user_id,
            filename=document.file_name,
        )

        # Security validation
        security_validator = context.bot_data.get("security_validator")
        if security_validator:
            valid, error = security_validator.validate_filename(document.file_name)
            if not valid:
                await update.message.reply_text(f"File rejected: {error}")
                return

        # Size check
        max_size = 10 * 1024 * 1024
        if document.file_size > max_size:
            await update.message.reply_text(
                f"File too large ({document.file_size / 1024 / 1024:.1f}MB). Max: 10MB."
            )
            return

        chat = update.message.chat
        await chat.send_action("typing")
        progress_msg = await update.message.reply_text("Working...")

        # Try enhanced file handler, fall back to basic
        features = context.bot_data.get("features")
        file_handler = features.get_file_handler() if features else None
        prompt: Optional[str] = None

        if file_handler:
            try:
                processed_file = await file_handler.handle_document_upload(
                    document,
                    user_id,
                    update.message.caption or "Please review this file:",
                )
                prompt = processed_file.prompt
            except Exception:
                file_handler = None

        if not file_handler:
            file = await document.get_file()
            file_bytes = await file.download_as_bytearray()
            try:
                content = file_bytes.decode("utf-8")
                if len(content) > 50000:
                    content = content[:50000] + "\n... (truncated)"
                caption = update.message.caption or "Please review this file:"
                prompt = (
                    f"{caption}\n\n**File:** `{document.file_name}`\n\n"
                    f"```\n{content}\n```"
                )
            except UnicodeDecodeError:
                await progress_msg.edit_text(
                    "Unsupported file format. Must be text-based (UTF-8)."
                )
                return

        # Process with Claude
        claude_integration = context.bot_data.get("claude_integration")
        if not claude_integration:
            await progress_msg.edit_text(
                "Claude integration not available. Check configuration."
            )
            return

        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        session_id = context.user_data.get("claude_session_id")

        # Check if /new was used — skip auto-resume for this first message.
        # Flag is only cleared after a successful run so retries keep the intent.
        force_new = bool(context.user_data.get("force_new_session"))

        verbose_level = self._get_verbose_level(context)
        tool_log: List[Dict[str, Any]] = []
        mcp_images_doc: List[ImageAttachment] = []
        on_stream = self._make_stream_callback(
            verbose_level,
            progress_msg,
            tool_log,
            time.time(),
            mcp_images=mcp_images_doc,
            approved_directory=self.settings.approved_directory,
            update=update,
            context=context,
        )

        heartbeat = self._start_typing_heartbeat(chat)
        try:
            tg_ctx = {
                "bot": context.bot,
                "chat_id": chat.id,
                "user_id": user_id,
                "thread_id": getattr(update.message, "message_thread_id", None)
                if update.message
                else None,
            }
            claude_response = await claude_integration.run_command(
                prompt=prompt,
                working_directory=current_dir,
                user_id=user_id,
                session_id=session_id,
                on_stream=on_stream,
                force_new=force_new,
                telegram_context=tg_ctx,
            )

            if force_new:
                context.user_data["force_new_session"] = False

            context.user_data["claude_session_id"] = claude_response.session_id

            from .handlers.message import _update_working_directory_from_claude_response

            _update_working_directory_from_claude_response(
                claude_response, context, self.settings, user_id
            )

            from .utils.formatting import ResponseFormatter

            formatter = ResponseFormatter(self.settings)
            formatted_messages = formatter.format_claude_response(
                claude_response.content
            )

            try:
                await progress_msg.delete()
            except Exception:
                logger.debug("Failed to delete progress message, ignoring")

            # Use MCP-collected images (from send_image_to_user tool calls)
            images: List[ImageAttachment] = mcp_images_doc

            caption_sent = False
            if images and len(formatted_messages) == 1:
                msg = formatted_messages[0]
                if msg.text and len(msg.text) <= 1024:
                    try:
                        caption_sent = await self._send_images(
                            update,
                            images,
                            reply_to_message_id=update.message.message_id,
                            caption=msg.text,
                            caption_parse_mode=msg.parse_mode,
                        )
                    except Exception as img_err:
                        logger.warning("Image+caption send failed", error=str(img_err))

            if not caption_sent:
                for i, message in enumerate(formatted_messages):
                    await update.message.reply_text(
                        message.text,
                        parse_mode=message.parse_mode,
                        reply_markup=None,
                        reply_to_message_id=(
                            update.message.message_id if i == 0 else None
                        ),
                    )
                    if i < len(formatted_messages) - 1:
                        await asyncio.sleep(0.5)

                if images:
                    try:
                        await self._send_images(
                            update,
                            images,
                            reply_to_message_id=update.message.message_id,
                        )
                    except Exception as img_err:
                        logger.warning("Image send failed", error=str(img_err))

        except Exception as e:
            from .handlers.message import _format_error_message

            await progress_msg.edit_text(_format_error_message(e), parse_mode="HTML")
            logger.error("Claude file processing failed", error=str(e), user_id=user_id)
        finally:
            heartbeat.cancel()

    async def agentic_photo(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Process photo -> Claude, minimal chrome."""
        user_id = update.effective_user.id

        features = context.bot_data.get("features")
        image_handler = features.get_image_handler() if features else None

        if not image_handler:
            await update.message.reply_text("Photo processing is not available.")
            return

        chat = update.message.chat
        await chat.send_action("typing")
        progress_msg = await update.message.reply_text("Working...")

        try:
            photo = update.message.photo[-1]
            processed_image = await image_handler.process_image(
                photo, update.message.caption
            )
            fmt = processed_image.metadata.get("format", "png")
            images = [
                {
                    "data": processed_image.base64_data,
                    "media_type": _MEDIA_TYPE_MAP.get(fmt, "image/png"),
                }
            ]

            await self._handle_agentic_media_message(
                update=update,
                context=context,
                prompt=processed_image.prompt,
                progress_msg=progress_msg,
                user_id=user_id,
                chat=chat,
                images=images,
            )

        except Exception as e:
            from .handlers.message import _format_error_message

            await progress_msg.edit_text(_format_error_message(e), parse_mode="HTML")
            logger.error(
                "Claude photo processing failed", error=str(e), user_id=user_id
            )

    async def agentic_voice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Transcribe voice message -> Claude, minimal chrome."""
        user_id = update.effective_user.id

        features = context.bot_data.get("features")
        voice_handler = features.get_voice_handler() if features else None

        if not voice_handler:
            await update.message.reply_text(self._voice_unavailable_message())
            return

        chat = update.message.chat
        await chat.send_action("typing")
        progress_msg = await update.message.reply_text("Transcribing...")

        try:
            voice = update.message.voice
            processed_voice = await voice_handler.process_voice_message(
                voice, update.message.caption
            )

            await progress_msg.edit_text("Working...")
            await self._handle_agentic_media_message(
                update=update,
                context=context,
                prompt=processed_voice.prompt,
                progress_msg=progress_msg,
                user_id=user_id,
                chat=chat,
            )

        except Exception as e:
            from .handlers.message import _format_error_message

            await progress_msg.edit_text(_format_error_message(e), parse_mode="HTML")
            logger.error(
                "Claude voice processing failed", error=str(e), user_id=user_id
            )

    async def group_mention(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle @botname mentions in group chats from allowed users.

        Privacy Mode must be disabled via BotFather for this handler to receive messages.
        Draft streaming is disabled in groups (private-chat-only feature).
        Replies are always quoted to the original mention message.
        """
        user_id = update.effective_user.id
        chat_id = update.effective_chat.id

        # Use effective_message to handle both new and edited messages
        msg = update.effective_message
        if msg is None:
            logger.debug("No effective_message in group update", user_id=user_id)
            return

        # Gate: check allowed_groups (None = allow all)
        if self.settings.allowed_groups is not None:
            if chat_id not in self.settings.allowed_groups:
                logger.info(
                    "Bot not allowed in group",
                    chat_id=chat_id,
                    user_id=user_id,
                    allowed_groups=self.settings.allowed_groups,
                )
                return  # Silent ignore — don't leak bot presence

        # Gate: check allowed_group_users (None = allow all)
        if self.settings.allowed_group_users is not None:
            if user_id not in self.settings.allowed_group_users:
                logger.info("Unauthorized group user", user_id=user_id)
                return  # Silent ignore — don't leak bot presence

        # Strip @botname prefix from message (case-insensitive, handles comma)
        text = msg.text
        bot_username = self.settings.telegram_bot_username
        text = re.sub(
            rf"@{re.escape(bot_username)}\s*,?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()

        if not text:
            await msg.reply_text(
                "Hi! What can I help you with?",
                reply_to_message_id=msg.message_id,
            )
            return

        chat = msg.chat
        logger.info(
            "Group mention",
            user_id=user_id,
            chat_id=chat.id,
            text_preview=text[:100],
        )

        # Rate limit check
        rate_limiter = context.bot_data.get("rate_limiter")
        if rate_limiter:
            allowed, limit_message = await rate_limiter.check_rate_limit(user_id, 0.001)
            if not allowed:
                await msg.reply_text(
                    f"⏱️ {limit_message}",
                    reply_to_message_id=msg.message_id,
                )
                return

        await chat.send_action("typing")

        # Progress message with Stop button (same as agentic_text)
        interrupt_event = asyncio.Event()
        stop_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Stop", callback_data=f"stop:{user_id}")]]
        )
        progress_msg = await msg.reply_text(
            "Working...",
            reply_markup=stop_kb,
            reply_to_message_id=msg.message_id,
        )

        # Register active request for stop callback
        active_request = ActiveRequest(
            user_id=user_id,
            interrupt_event=interrupt_event,
            progress_msg=progress_msg,
        )
        self._active_requests[user_id] = active_request

        claude_integration = context.bot_data.get("claude_integration")
        if not claude_integration:
            self._active_requests.pop(user_id, None)
            await progress_msg.edit_text(
                "Claude integration not available. Check configuration.",
                reply_markup=None,
            )
            return

        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        session_id = context.user_data.get("claude_session_id")
        force_new = bool(context.user_data.get("force_new_session"))

        # Stream callback (NO draft streaming in groups)
        verbose_level = self._get_verbose_level(context)
        tool_log: List[Dict[str, Any]] = []
        start_time = time.time()
        mcp_images: List[ImageAttachment] = []

        on_stream = self._make_stream_callback(
            verbose_level,
            progress_msg,
            tool_log,
            start_time,
            reply_markup=stop_kb,
            mcp_images=mcp_images,
            approved_directory=self.settings.approved_directory,
            draft_streamer=None,  # No drafts in groups
            interrupt_event=interrupt_event,
            update=update,
            context=context,
        )

        heartbeat = self._start_typing_heartbeat(chat)

        success = True
        try:
            tg_ctx = {
                "bot": context.bot,
                "chat_id": chat.id,
                "user_id": user_id,
                "thread_id": getattr(update.message, "message_thread_id", None)
                if update.message
                else None,
            }
            claude_response = await claude_integration.run_command(
                prompt=text,
                working_directory=current_dir,
                user_id=user_id,
                session_id=session_id,
                on_stream=on_stream,
                force_new=force_new,
                interrupt_event=interrupt_event,
                telegram_context=tg_ctx,
            )

            if force_new:
                context.user_data["force_new_session"] = False

            context.user_data["claude_session_id"] = claude_response.session_id

            from .handlers.message import _update_working_directory_from_claude_response

            _update_working_directory_from_claude_response(
                claude_response, context, self.settings, user_id
            )

            storage = context.bot_data.get("storage")
            if storage:
                try:
                    await storage.save_claude_interaction(
                        user_id=user_id,
                        session_id=claude_response.session_id,
                        prompt=text,
                        response=claude_response,
                        ip_address=None,
                    )
                except Exception as e:
                    logger.warning("Failed to log interaction", error=str(e))

            from .utils.formatting import ResponseFormatter

            formatter = ResponseFormatter(self.settings)

            response_content = claude_response.content
            if claude_response.interrupted:
                response_content = (
                    response_content or ""
                ) + "\n\n_(Interrupted by user)_"

            formatted_messages = formatter.format_claude_response(response_content)

        except Exception as e:
            success = False
            logger.error("Claude integration failed", error=str(e), user_id=user_id)
            from .handlers.message import _format_error_message
            from .utils.formatting import FormattedMessage

            formatted_messages = [
                FormattedMessage(_format_error_message(e), parse_mode="HTML")
            ]
        finally:
            heartbeat.cancel()
            self._active_requests.pop(user_id, None)

        try:
            await progress_msg.delete()
        except Exception:
            logger.debug("Failed to delete progress message, ignoring")

        images: List[ImageAttachment] = mcp_images

        # Send response (always quote in groups)
        caption_sent = False
        if images and len(formatted_messages) == 1:
            msg = formatted_messages[0]
            if msg.text and len(msg.text) <= 1024:
                try:
                    caption_sent = await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                        caption=msg.text,
                    )
                except Exception:
                    logger.debug("Failed to send images with caption", user_id=user_id)

        if not caption_sent:
            if images:
                try:
                    await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                    )
                except Exception:
                    logger.debug("Failed to send images", user_id=user_id)

            for msg in formatted_messages:
                try:
                    await update.message.reply_text(
                        msg.text,
                        parse_mode=msg.parse_mode,
                        reply_to_message_id=update.message.message_id,
                    )
                except Exception as e:
                    logger.warning(
                        "Group response send failed",
                        error=str(e),
                        user_id=user_id,
                    )
                    break

    async def _handle_agentic_media_message(
        self,
        *,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        prompt: str,
        progress_msg: Any,
        user_id: int,
        chat: Any,
        images: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        """Run a media-derived prompt through Claude and send responses."""
        claude_integration = context.bot_data.get("claude_integration")
        if not claude_integration:
            await progress_msg.edit_text(
                "Claude integration not available. Check configuration."
            )
            return

        current_dir = context.user_data.get(
            "current_directory", self.settings.approved_directory
        )
        session_id = context.user_data.get("claude_session_id")
        force_new = bool(context.user_data.get("force_new_session"))

        verbose_level = self._get_verbose_level(context)
        tool_log: List[Dict[str, Any]] = []
        mcp_images_media: List[ImageAttachment] = []
        on_stream = self._make_stream_callback(
            verbose_level,
            progress_msg,
            tool_log,
            time.time(),
            mcp_images=mcp_images_media,
            approved_directory=self.settings.approved_directory,
            update=update,
            context=context,
        )

        heartbeat = self._start_typing_heartbeat(chat)
        try:
            claude_response = await claude_integration.run_command(
                prompt=prompt,
                working_directory=current_dir,
                user_id=user_id,
                session_id=session_id,
                on_stream=on_stream,
                force_new=force_new,
                images=images,
            )
        finally:
            heartbeat.cancel()

        if force_new:
            context.user_data["force_new_session"] = False

        context.user_data["claude_session_id"] = claude_response.session_id

        from .handlers.message import _update_working_directory_from_claude_response

        _update_working_directory_from_claude_response(
            claude_response, context, self.settings, user_id
        )

        from .utils.formatting import ResponseFormatter

        formatter = ResponseFormatter(self.settings)
        formatted_messages = formatter.format_claude_response(claude_response.content)

        try:
            await progress_msg.delete()
        except Exception:
            logger.debug("Failed to delete progress message, ignoring")

        # Use MCP-collected images (from send_image_to_user tool calls).
        images: List[ImageAttachment] = mcp_images_media

        caption_sent = False
        if images and len(formatted_messages) == 1:
            msg = formatted_messages[0]
            if msg.text and len(msg.text) <= 1024:
                try:
                    caption_sent = await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                        caption=msg.text,
                        caption_parse_mode=msg.parse_mode,
                    )
                except Exception as img_err:
                    logger.warning("Image+caption send failed", error=str(img_err))

        if not caption_sent:
            for i, message in enumerate(formatted_messages):
                if not message.text or not message.text.strip():
                    continue
                await update.message.reply_text(
                    message.text,
                    parse_mode=message.parse_mode,
                    reply_markup=None,
                    reply_to_message_id=(update.message.message_id if i == 0 else None),
                )
                if i < len(formatted_messages) - 1:
                    await asyncio.sleep(0.5)

            if images:
                try:
                    await self._send_images(
                        update,
                        images,
                        reply_to_message_id=update.message.message_id,
                    )
                except Exception as img_err:
                    logger.warning("Image send failed", error=str(img_err))

    async def _handle_unknown_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Forward unknown slash commands to Claude in agentic mode.

        Known commands are handled by their own CommandHandlers (group 0);
        this handler fires for *every* COMMAND message in group 10 but
        returns immediately when the command is registered, preventing
        double execution.
        """
        msg = update.effective_message
        if not msg or not msg.text:
            return
        cmd = msg.text.split()[0].lstrip("/").split("@")[0].lower()
        if cmd in self._known_commands:
            return  # let the registered CommandHandler take care of it
        # Forward unrecognised /commands to Claude as natural language
        await self.agentic_text(update, context)

    def _voice_unavailable_message(self) -> str:
        """Return provider-aware guidance when voice feature is unavailable."""
        if self.settings.voice_provider == "local":
            return (
                "Voice processing is not available. "
                "Ensure whisper.cpp is installed and the model file exists. "
                "Check WHISPER_CPP_BINARY_PATH and WHISPER_CPP_MODEL_PATH settings."
            )
        return (
            "Voice processing is not available. "
            f"Set {self.settings.voice_provider_api_key_env} "
            f"for {self.settings.voice_provider_display_name} and install "
            'voice extras with: pip install "claude-code-telegram[voice]"'
        )

    async def agentic_repo(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """List repos in workspace or switch to one.

        /repo          — list subdirectories with git indicators
        /repo <name>   — switch to that directory, resume session if available
        """
        args = update.message.text.split()[1:] if update.message.text else []
        base = self.settings.approved_directory
        current_dir = context.user_data.get("current_directory", base)

        if args:
            # Switch to named repo
            target_name = args[0]
            target_path = base / target_name
            if not target_path.is_dir():
                await update.message.reply_text(
                    f"Directory not found: <code>{escape_html(target_name)}</code>",
                    parse_mode="HTML",
                )
                return

            context.user_data["current_directory"] = target_path

            # Try to find a resumable session
            claude_integration = context.bot_data.get("claude_integration")
            session_id = None
            if claude_integration:
                existing = await claude_integration._find_resumable_session(
                    update.effective_user.id, target_path
                )
                if existing:
                    session_id = existing.session_id
            context.user_data["claude_session_id"] = session_id

            is_git = (target_path / ".git").is_dir()
            git_badge = " (git)" if is_git else ""
            session_badge = " · session resumed" if session_id else ""

            await update.message.reply_text(
                f"Switched to <code>{escape_html(target_name)}/</code>"
                f"{git_badge}{session_badge}",
                parse_mode="HTML",
            )
            return

        # No args — list repos
        try:
            entries = sorted(
                [
                    d
                    for d in base.iterdir()
                    if d.is_dir() and not d.name.startswith(".")
                ],
                key=lambda d: d.name,
            )
        except OSError as e:
            await update.message.reply_text(f"Error reading workspace: {e}")
            return

        if not entries:
            await update.message.reply_text(
                f"No repos in <code>{escape_html(str(base))}</code>.\n"
                'Clone one by telling me, e.g. <i>"clone org/repo"</i>.',
                parse_mode="HTML",
            )
            return

        lines: List[str] = []
        keyboard_rows: List[list] = []  # type: ignore[type-arg]
        current_name = current_dir.name if current_dir != base else None

        for d in entries:
            is_git = (d / ".git").is_dir()
            icon = "\U0001f4e6" if is_git else "\U0001f4c1"
            marker = " \u25c0" if d.name == current_name else ""
            lines.append(f"{icon} <code>{escape_html(d.name)}/</code>{marker}")

        # Build inline keyboard (2 per row)
        for i in range(0, len(entries), 2):
            row = []
            for j in range(2):
                if i + j < len(entries):
                    name = entries[i + j].name
                    row.append(InlineKeyboardButton(name, callback_data=f"cd:{name}"))
            keyboard_rows.append(row)

        reply_markup = InlineKeyboardMarkup(keyboard_rows)

        await update.message.reply_text(
            "<b>Repos</b>\n\n" + "\n".join(lines),
            parse_mode="HTML",
            reply_markup=reply_markup,
        )

    async def _handle_stop_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle stop: callbacks — interrupt a running Claude request."""
        query = update.callback_query
        target_user_id = int(query.data.split(":", 1)[1])

        # Only the requesting user can stop their own request
        if query.from_user.id != target_user_id:
            await query.answer(
                "Only the requesting user can stop this.", show_alert=True
            )
            return

        active = self._active_requests.get(target_user_id)
        if not active:
            await query.answer("Already completed.", show_alert=False)
            return
        if active.interrupted:
            await query.answer("Already stopping...", show_alert=False)
            return

        active.interrupt_event.set()
        active.interrupted = True
        await query.answer("Stopping...", show_alert=False)

        try:
            await active.progress_msg.edit_text("Stopping...", reply_markup=None)
        except Exception:
            pass

    async def _agentic_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle cd: callbacks — switch directory and resume session if available."""
        query = update.callback_query
        await query.answer()

        data = query.data
        _, project_name = data.split(":", 1)

        base = self.settings.approved_directory
        new_path = base / project_name

        if not new_path.is_dir():
            await query.edit_message_text(
                f"Directory not found: <code>{escape_html(project_name)}</code>",
                parse_mode="HTML",
            )
            return

        context.user_data["current_directory"] = new_path

        # Look for a resumable session instead of always clearing
        claude_integration = context.bot_data.get("claude_integration")
        session_id = None
        if claude_integration:
            existing = await claude_integration._find_resumable_session(
                query.from_user.id, new_path
            )
            if existing:
                session_id = existing.session_id
        context.user_data["claude_session_id"] = session_id

        is_git = (new_path / ".git").is_dir()
        git_badge = " (git)" if is_git else ""
        session_badge = " · session resumed" if session_id else ""

        await query.edit_message_text(
            f"Switched to <code>{escape_html(project_name)}/</code>"
            f"{git_badge}{session_badge}",
            parse_mode="HTML",
        )

        # Audit log
        audit_logger = context.bot_data.get("audit_logger")
        if audit_logger:
            await audit_logger.log_command(
                user_id=query.from_user.id,
                command="cd",
                args=[project_name],
                success=True,
                bot_id=context.bot_data.get("bot_id", "default"),
            )

    # --- Task management commands (boss-side delegation) ---

    async def tasks_list_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """List recent delegated tasks."""
        persistent_queue = context.bot_data.get("persistent_queue")
        if persistent_queue is None:
            await update.message.reply_text("Task queue not initialized.")
            return

        active = persistent_queue.get_active_tasks()
        queue_size = persistent_queue.size()

        lines: List[str] = ["<b>Delegated Tasks</b>\n"]
        if not active and queue_size == 0:
            lines.append("No tasks in queue. Delegate work with /new or tell me a task.")
        else:
            if active:
                lines.append(f"Active: {len(active)}")
                for task_id, status in list(active.items())[:10]:
                    short_id = task_id[:8]
                    lines.append(f"  {short_id}... — {status}")
            if queue_size > 0:
                lines.append(f"Queued: {queue_size}")

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def task_status_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Get status for a specific task: /task_status {task_id}."""
        if not update.message:
            return
        args = update.message.text.split()[1:] if update.message.text else []
        if not args:
            await update.message.reply_text(
                "Usage: <code>/task_status &lt;task_id&gt;</code>",
                parse_mode="HTML",
            )
            return

        task_id = args[0]
        persistent_queue = context.bot_data.get("persistent_queue")
        boss_monitor = context.bot_data.get("boss_task_monitor")

        if persistent_queue is None:
            await update.message.reply_text("Task queue not initialized.")
            return

        # Check if task is active
        active = persistent_queue.get_active_tasks()
        is_active = task_id in active

        # Get detailed status from boss monitor
        status_entry = None
        if boss_monitor:
            status_entry = await boss_monitor.get_task_status(task_id)

        lines: List[str] = [f"<b>Task Status</b>\n"]
        lines.append(f"ID: <code>{escape_html(task_id)}</code>")
        lines.append(f"Active: {'yes' if is_active else 'no'}")

        if status_entry:
            lines.append(f"Worker: <code>{escape_html(status_entry.worker_bot_id)}</code>")
            lines.append(f"Phase: {escape_html(status_entry.phase)}")
            if status_entry.tool_name:
                lines.append(f"Tool: <code>{escape_html(status_entry.tool_name)}</code>")
            lines.append(f"Elapsed: {status_entry.elapsed_seconds:.1f}s")
            if status_entry.session_id:
                lines.append(f"Session: <code>{escape_html(status_entry.session_id)}</code>")

            # Show inline keyboard if stalled
            now = datetime.now(UTC)
            age = (now - status_entry.timestamp).total_seconds()
            stalled = age > 120  # ANOMALY_THRESHOLD_SECONDS

            if stalled or is_active:
                keyboard = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(
                            "Retry", callback_data=f"status_retry:{task_id}"
                        ),
                        InlineKeyboardButton(
                            "Cancel", callback_data=f"status_cancel:{task_id}"
                        ),
                    ],
                ])
                await update.message.reply_text(
                    "\n".join(lines), parse_mode="HTML", reply_markup=keyboard
                )
                return

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def retry_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Retry a failed task: /retry {task_id}."""
        if not update.message:
            return
        args = update.message.text.split()[1:] if update.message.text else []
        if not args:
            await update.message.reply_text(
                "Usage: <code>/retry &lt;task_id&gt;</code>",
                parse_mode="HTML",
            )
            return

        task_id = args[0]
        persistent_queue = context.bot_data.get("persistent_queue")

        if persistent_queue is None:
            await update.message.reply_text("Task queue not initialized.")
            return

        # Check if task exists in active tasks
        active = persistent_queue.get_active_tasks()
        if task_id not in active:
            await update.message.reply_text(
                f"Task <code>{escape_html(task_id)}</code> not found in active tasks."
            )
            return

        await update.message.reply_text(
            f"Task <code>{escape_html(task_id)}</code> marked for retry. "
            f"It will be re-enqueued when the current attempt times out or fails."
        )

    async def cancel_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Cancel a task: /cancel {task_id}."""
        if not update.message:
            return
        args = update.message.text.split()[1:] if update.message.text else []
        if not args:
            await update.message.reply_text(
                "Usage: <code>/cancel &lt;task_id&gt;</code>",
                parse_mode="HTML",
            )
            return

        task_id = args[0]
        persistent_queue = context.bot_data.get("persistent_queue")
        task_dispatcher = context.bot_data.get("task_dispatcher")

        if persistent_queue is None:
            await update.message.reply_text("Task queue not initialized.")
            return

        active = persistent_queue.get_active_tasks()
        if task_id not in active:
            await update.message.reply_text(
                f"Task <code>{escape_html(task_id)}</code> not found in active tasks."
            )
            return

        # Cancel timeout and mark as failed
        if task_dispatcher:
            task_dispatcher._timeout_manager.cancel_timeout(task_id)

        await persistent_queue.mark_failed(task_id)

        await update.message.reply_text(
            f"Task <code>{escape_html(task_id)}</code> cancelled."
        )

    async def _handle_status_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle status_retry:, status_cancel:, status_details: callbacks."""
        query = update.callback_query
        if query is None:
            return

        try:
            await query.answer()
        except Exception:
            pass

        # Parse callback_data: status_action:task_id
        parts = query.data.split(":", 1)
        if len(parts) < 2:
            return

        action = parts[0]  # status_retry, status_cancel, status_details
        task_id = parts[1]

        if action == "status_retry":
            await self._handle_status_retry(query, task_id, context)
        elif action == "status_cancel":
            await self._handle_status_cancel(query, task_id, context)
        elif action == "status_details":
            await self._handle_status_details(query, task_id, context)

    async def _handle_status_retry(
        self, query: Any, task_id: str, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle retry callback for a failed task."""
        persistent_queue = context.bot_data.get("persistent_queue")
        if persistent_queue is None:
            await query.edit_message_text("Task queue not initialized.")
            return

        # Remove from active and re-enqueue
        if task_id in persistent_queue.get_active_tasks():
            await persistent_queue.mark_failed(task_id)

        task_dispatcher = context.bot_data.get("task_dispatcher")
        if task_dispatcher:
            task_dispatcher._timeout_manager.cancel_timeout(task_id)

        await query.edit_message_text(
            f"Task <code>{escape_html(task_id)}</code> queued for retry.",
            parse_mode="HTML",
        )

    async def _handle_status_cancel(
        self, query: Any, task_id: str, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle cancel callback for a failed task."""
        persistent_queue = context.bot_data.get("persistent_queue")
        task_dispatcher = context.bot_data.get("task_dispatcher")

        if persistent_queue:
            if task_id in persistent_queue.get_active_tasks():
                await persistent_queue.mark_failed(task_id)

        if task_dispatcher:
            task_dispatcher._timeout_manager.cancel_timeout(task_id)

        await query.edit_message_text(
            f"Task <code>{escape_html(task_id)}</code> cancelled.",
            parse_mode="HTML",
        )

    async def _handle_status_details(
        self, query: Any, task_id: str, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle details callback — show full task info."""
        persistent_queue = context.bot_data.get("persistent_queue")
        boss_monitor = context.bot_data.get("boss_task_monitor")

        if persistent_queue is None:
            await query.edit_message_text("Task queue not initialized.")
            return

        active = persistent_queue.get_active_tasks()
        is_active = task_id in active

        status_entry = None
        if boss_monitor:
            status_entry = await boss_monitor.get_task_status(task_id)

        lines: List[str] = [f"<b>Task Details</b>\n"]
        lines.append(f"ID: <code>{escape_html(task_id)}</code>")
        lines.append(f"Active: {'yes' if is_active else 'no'}")

        if status_entry:
            lines.append(f"Worker: <code>{escape_html(status_entry.worker_bot_id)}</code>")
            lines.append(f"Phase: {escape_html(status_entry.phase)}")
            if status_entry.tool_name:
                lines.append(f"Tool: <code>{escape_html(status_entry.tool_name)}</code>")
            lines.append(f"Elapsed: {status_entry.elapsed_seconds:.1f}s")
            if status_entry.session_id:
                lines.append(f"Session: <code>{escape_html(status_entry.session_id)}</code>")
            if status_entry.files_modified:
                lines.append(
                    f"Files: {', '.join(escape_html(f) for f in status_entry.files_modified)}"
                )
        else:
            lines.append("No detailed status available.")

        await query.edit_message_text("\n".join(lines), parse_mode="HTML")

    @staticmethod
    def _build_delegate_task_hook(
        persistent_queue: Any,
        agent_registry: Any,
        chat_id: int,
    ) -> Optional[Any]:
        """Build the PreToolUse hook for delegate_task tool.

        Returns None if no persistent queue is available.
        """
        if persistent_queue is None or agent_registry is None:
            return None

        from ..claude.tools import make_delegate_task_hook

        return make_delegate_task_hook(
            persistent_queue=persistent_queue,
            agent_registry=agent_registry,
            boss_chat_id=chat_id,
        )
