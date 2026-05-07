"""Claude Code Python SDK integration."""

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Protocol

import structlog
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    CLIConnectionError,
    CLIJSONDecodeError,
    CLINotFoundError,
    HookMatcher,
    Message,
    PermissionResultAllow,
    PermissionResultDeny,
    ProcessError,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolPermissionContext,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk._errors import MessageParseError
from claude_agent_sdk._internal.message_parser import parse_message
from claude_agent_sdk.types import StreamEvent


@dataclass
class TelegramContext:
    """Minimal Telegram context passed to PreToolUse hooks."""
    bot: Any
    chat_id: int
    user_id: int
    thread_id: Optional[int] = None

from ..config.settings import Settings
from ..security.validators import SecurityValidator
from .exceptions import (
    ClaudeMCPError,
    ClaudeParsingError,
    ClaudeProcessError,
    ClaudeTimeoutError,
)
from .monitor import _is_claude_internal_path, check_bash_directory_boundary

logger = structlog.get_logger()

# ─── Custom tool protocol ─────────────────────────────────────────────────


class CustomTool(Protocol):
    """Interface for custom Telegram tools callable by Claude."""

    name: str
    description: str
    parameters: Dict[str, Any]

    async def execute(self, **kwargs) -> str:
        """Execute the tool and return result text."""
        ...


# ─── Built-in custom tools ────────────────────────────────────────────────


def _make_send_poll_tool(bot) -> CustomTool:
    """Create a send_poll tool that uses the Telegram Bot API."""

    class SendPollTool:
        name = "send_poll"
        description = "Send a poll to the current chat"
        parameters = {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Poll question"},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of poll options",
                },
            },
            "required": ["question", "options"],
        }

        def __init__(self):
            self._bot = bot

        async def execute(self, question: str, options: List[str], **kwargs) -> str:
            try:
                chat_id = kwargs.get("_chat_id")
                await self._bot.send_poll(
                    chat_id=chat_id,
                    question=question,
                    options=options[:10],  # Telegram max 10 options
                )
                return f"✅ Poll sent: {question}"
            except Exception as e:
                return f"❌ Failed to send poll: {e}"

    return SendPollTool()


def _make_pin_message_tool(bot) -> CustomTool:
    """Create a pin_message tool."""

    class PinMessageTool:
        name = "pin_message"
        description = "Pin a message in the current chat"
        parameters = {
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "integer",
                    "description": "ID of the message to pin",
                },
            },
            "required": ["message_id"],
        }

        def __init__(self):
            self._bot = bot

        async def execute(self, message_id: int, **kwargs) -> str:
            try:
                chat_id = kwargs.get("_chat_id")
                await self._bot.pin_chat_message(chat_id=chat_id, message_id=message_id)
                return f"✅ Message {message_id} pinned"
            except Exception as e:
                return f"❌ Failed to pin message: {e}"

    return PinMessageTool()


def _make_unpin_message_tool(bot) -> CustomTool:
    """Create an unpin_message tool."""

    class UnpinMessageTool:
        name = "unpin_message"
        description = "Unpin the pinned message in the current chat"
        parameters = {
            "type": "object",
            "properties": {},
            "required": [],
        }

        def __init__(self):
            self._bot = bot

        async def execute(self, **kwargs) -> str:
            try:
                chat_id = kwargs.get("_chat_id")
                await self._bot.unpin_chat_message(chat_id=chat_id)
                return "✅ Message unpinned"
            except Exception as e:
                return f"❌ Failed to unpin message: {e}"

    return UnpinMessageTool()


# Fallback message when Claude produces no text but did use tools.
TASK_COMPLETED_MSG = "✅ Task completed. Tools used: {tools_summary}"


@dataclass
class ClaudeResponse:
    """Response from Claude Code SDK."""

    content: str
    session_id: str
    cost: float
    duration_ms: int
    num_turns: int
    is_error: bool = False
    error_type: Optional[str] = None
    tools_used: List[Dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False


@dataclass
class StreamUpdate:
    """Streaming update from Claude SDK."""

    type: str  # 'assistant', 'user', 'system', 'result', 'stream_delta'
    content: Optional[str] = None
    thinking: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None
    progress: Optional[Dict[str, Any]] = None

    def get_tool_names(self) -> List[str]:
        """Return tool names from the stream payload."""
        names: List[str] = []

        if self.tool_calls:
            for tool_call in self.tool_calls:
                name = tool_call.get("name") if isinstance(tool_call, dict) else None
                if isinstance(name, str) and name:
                    names.append(name)

        if self.metadata:
            tool_name = self.metadata.get("tool_name")
            if isinstance(tool_name, str) and tool_name:
                names.append(tool_name)

            metadata_tools = self.metadata.get("tools")
            if isinstance(metadata_tools, list):
                for tool in metadata_tools:
                    if isinstance(tool, dict):
                        name = tool.get("name")
                    elif isinstance(tool, str):
                        name = tool
                    else:
                        name = None

                    if isinstance(name, str) and name:
                        names.append(name)

        # Preserve insertion order while de-duplicating.
        return list(dict.fromkeys(names))

    def is_error(self) -> bool:
        """Check whether this stream update represents an error."""
        if self.type == "error":
            return True

        if self.metadata:
            if self.metadata.get("is_error") is True:
                return True
            status = self.metadata.get("status")
            if isinstance(status, str) and status.lower() == "error":
                return True
            error_val = self.metadata.get("error")
            if isinstance(error_val, str) and error_val:
                return True
            error_msg_val = self.metadata.get("error_message")
            if isinstance(error_msg_val, str) and error_msg_val:
                return True

        if self.progress:
            status = self.progress.get("status")
            if isinstance(status, str) and status.lower() == "error":
                return True

        return False

    def get_error_message(self) -> str:
        """Get the best available error message from the stream payload."""
        if self.metadata:
            for key in ("error_message", "error", "message"):
                value = self.metadata.get(key)
                if isinstance(value, str) and value.strip():
                    return value

        if isinstance(self.content, str) and self.content.strip():
            return self.content

        if self.progress:
            value = self.progress.get("error")
            if isinstance(value, str) and value.strip():
                return value

        return "Unknown error"

    def get_progress_percentage(self) -> Optional[int]:
        """Extract progress percentage if present."""

        def _to_int(value: Any) -> Optional[int]:
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str) and value.strip():
                try:
                    return int(float(value))
                except ValueError:
                    return None
            return None

        if self.progress:
            for key in ("percentage", "percent", "progress"):
                percentage = _to_int(self.progress.get(key))
                if percentage is not None:
                    return max(0, min(100, percentage))

            step = _to_int(self.progress.get("step"))
            total_steps = _to_int(self.progress.get("total_steps"))
            if step is not None and total_steps and total_steps > 0:
                return max(0, min(100, int((step / total_steps) * 100)))

        if self.metadata:
            percentage = _to_int(self.metadata.get("progress_percentage"))
            if percentage is not None:
                return max(0, min(100, percentage))

        return None


def _make_can_use_tool_callback(
    security_validator: SecurityValidator,
    working_directory: Path,
    approved_directory: Path,
) -> Any:
    """Create a can_use_tool callback for SDK-level tool permission validation.

    The callback validates file path boundaries and bash directory boundaries
    *before* the SDK executes the tool, providing preventive security enforcement.
    """
    _FILE_TOOLS = {"Write", "Edit", "Read", "create_file", "edit_file", "read_file"}
    _BASH_TOOLS = {"Bash", "bash", "shell"}

    async def can_use_tool(
        tool_name: str,
        tool_input: Dict[str, Any],
        context: ToolPermissionContext,
    ) -> Any:
        # AskUserQuestion MUST be denied at SDK level — the SDK executes it
        # natively and blocks waiting for terminal input. Since we run without
        # a terminal, the CLI hangs forever. Instead, we deny with
        # interrupt=True so the SDK doesn't block. The stream handler
        # (message.py) detects the ToolUseBlock, sends an inline keyboard,
        # and fires the interrupt_event to cleanly cancel the run.
        # The bot then waits for the user's answer and resumes the session.
        # EnterPlanMode/ExitPlanMode are safe to allow (no blocking).
        if tool_name == "AskUserQuestion":
            return PermissionResultDeny(
                message="AskUserQuestion is handled by the bot UI",
                interrupt=True,
            )
        if tool_name in ("EnterPlanMode", "ExitPlanMode"):
            return PermissionResultAllow()

        # File path validation
        if tool_name in _FILE_TOOLS:
            file_path = tool_input.get("file_path") or tool_input.get("path")
            if file_path:
                # Allow Claude Code internal paths (~/.claude/plans/, etc.)
                if _is_claude_internal_path(file_path):
                    return PermissionResultAllow()

                valid, _resolved, error = security_validator.validate_path(
                    file_path, working_directory
                )
                if not valid:
                    logger.warning(
                        "can_use_tool denied file operation",
                        tool_name=tool_name,
                        file_path=file_path,
                        error=error,
                    )
                    return PermissionResultDeny(message=error or "Invalid file path")

        # Bash directory boundary validation
        if tool_name in _BASH_TOOLS:
            command = tool_input.get("command", "")
            if command:
                valid, error = check_bash_directory_boundary(
                    command, working_directory, approved_directory
                )
                if not valid:
                    logger.warning(
                        "can_use_tool denied bash command",
                        tool_name=tool_name,
                        command=command,
                        error=error,
                    )
                    return PermissionResultDeny(
                        message=error or "Bash directory boundary violation"
                    )

        return PermissionResultAllow()

    return can_use_tool


class ClaudeSDKManager:
    """Manage Claude Code SDK integration."""

    # Class-level counter tracking ALL CLI starts across all instances (multi-bot aware)
    _global_cli_start_count: int = 0

    def __init__(
        self,
        config: Settings,
        security_validator: Optional[SecurityValidator] = None,
    ):
        """Initialize SDK manager with configuration."""
        self.config = config
        self.security_validator = security_validator

        # Per-instance counter for this manager (typically 1:1 with bot)
        self._cli_start_count: int = 0

        # Set up environment for Claude Code SDK if API key is provided
        # If no API key is provided, the SDK will use existing CLI authentication
        if config.anthropic_api_key_str:
            os.environ["ANTHROPIC_API_KEY"] = config.anthropic_api_key_str
            logger.info("Using provided API key for Claude SDK authentication")
        else:
            logger.info("No API key provided, using existing Claude CLI authentication")

    def _is_retryable_error(self, exc: BaseException) -> bool:
        """Return True for transient errors that warrant a retry.
        asyncio.TimeoutError is intentional (user-configured timeout) — not retried.
        Only non-MCP CLIConnectionError is considered transient.
        """
        if isinstance(exc, CLIConnectionError):
            msg = str(exc).lower()
            return "mcp" not in msg  # "server" alone is too broad
        return False

    def _build_custom_tools_list(self) -> List[CustomTool]:
        """Build the list of custom Telegram tools for this session."""
        # Custom tools need a bot instance — passed via context during execution
        # For now, return empty list; tools are injected at runtime
        return []

    def register_custom_tools(
        self,
        bot,
        chat_id: Optional[int] = None,
        message_thread_id: Optional[int] = None,
    ) -> Dict[str, Callable]:
        """Register custom Telegram tools for Claude to use.

        Returns a dict of tool_name -> async function that Claude can call.
        These are registered as custom MCP tools via the hooks API.
        """
        tools: Dict[str, Callable] = {}

        async def send_poll(question: str, options: List[str]) -> str:
            """Send a poll to the current chat."""
            try:
                await bot.send_poll(
                    chat_id=chat_id,
                    question=question,
                    options=options[:10],
                    message_thread_id=message_thread_id,
                )
                return f"✅ Poll sent: {question}"
            except Exception as e:
                return f"❌ Failed to send poll: {e}"

        async def pin_message(message_id: int) -> str:
            """Pin a message in the current chat."""
            try:
                await bot.pin_chat_message(
                    chat_id=chat_id,
                    message_id=message_id,
                    message_thread_id=message_thread_id,
                )
                return f"✅ Message {message_id} pinned"
            except Exception as e:
                return f"❌ Failed to pin message: {e}"

        async def unpin_message() -> str:
            """Unpin the pinned message in the current chat."""
            try:
                await bot.unpin_chat_message(
                    chat_id=chat_id,
                    message_thread_id=message_thread_id,
                )
                return "✅ Message unpinned"
            except Exception as e:
                return f"❌ Failed to unpin message: {e}"

        tools["send_poll"] = send_poll
        tools["pin_message"] = pin_message
        tools["unpin_message"] = unpin_message

        logger.info("Custom tools registered", tools=list(tools.keys()))
        return tools

    async def execute_command(
        self,
        prompt: str,
        working_directory: Path,
        session_id: Optional[str] = None,
        continue_session: bool = False,
        stream_callback: Optional[Callable[[StreamUpdate], None]] = None,
        interrupt_event: Optional[asyncio.Event] = None,
        images: Optional[List[Dict[str, str]]] = None,
        plan_mode: bool = False,
        telegram_context: Optional["TelegramContext"] = None,
    ) -> ClaudeResponse:
        """Execute Claude Code command via SDK.

        Args:
            plan_mode: If True, disallow all execution tools so Claude
                only thinks and plans (no Bash, Write, Edit, etc.).
        """
        start_time = asyncio.get_event_loop().time()

        # Increment CLI start counters
        self._cli_start_count += 1
        ClaudeSDKManager._global_cli_start_count += 1
        logger.info(
            "CLI start tracked",
            instance_count=self._cli_start_count,
            global_count=ClaudeSDKManager._global_cli_start_count,
        )

        logger.info(
            "Starting Claude SDK command",
            working_directory=str(working_directory),
            session_id=session_id,
            continue_session=continue_session,
        )

        try:
            # Capture stderr from Claude CLI for better error diagnostics
            stderr_lines: List[str] = []

            def _stderr_callback(line: str) -> None:
                stderr_lines.append(line)
                logger.info("Claude CLI stderr", line=line)

            # Build system prompt, loading CLAUDE.md from working directory if present
            base_prompt = (
                f"All file operations must stay within {working_directory}. "
                "Use relative paths. "
                "IMPORTANT: If you create a TodoWrite list, you MUST complete ALL items before stopping. "
                "Do NOT report completion until every todo is done. "
                "Continue working autonomously — do not ask the user to continue or tell them to wait. "
                "Only stop when all todos are completed OR you hit a blocking error that requires user input."
            )
            claude_md_path = Path(working_directory) / "CLAUDE.md"
            if claude_md_path.exists():
                base_prompt += "\n\n" + claude_md_path.read_text(encoding="utf-8")
                logger.info(
                    "Loaded CLAUDE.md into system prompt",
                    path=str(claude_md_path),
                )

            # In plan mode, disallow ALL execution tools so Claude only
            # thinks and produces text plans without executing anything.
            if plan_mode:
                sdk_allowed_tools = None
                sdk_disallowed_tools = [
                    "Bash",
                    "Write",
                    "Edit",
                    "create_file",
                    "edit_file",
                    "read_file",
                    "Glob",
                    "Grep",
                    "LS",
                    "Task",
                    "TaskOutput",
                    "MultiEdit",
                    "NotebookRead",
                    "NotebookEdit",
                    "WebFetch",
                    "WebSearch",
                ]
                logger.info("Plan mode enabled — all execution tools disallowed")
            elif not self.config.safe_mode:
                # SAFE_MODE=off: no tool restrictions, no validation
                sdk_allowed_tools = None
                sdk_disallowed_tools = None
                logger.info("SAFE_MODE=off — all tool validation disabled")
            elif self.config.disable_tool_validation:
                sdk_allowed_tools = None
                sdk_disallowed_tools = None
            else:
                sdk_allowed_tools = self.config.claude_allowed_tools
                sdk_disallowed_tools = self.config.claude_disallowed_tools

            # Build Claude Agent options
            budget = (
                None
                if self.config.claude_disable_budget
                else (self.config.claude_max_cost_per_request or None)
            )

            # Pass API timeout to CLI via env — overrides settings.json
            # Use 24 hours max to prevent overflow; 0 means use CLI default
            timeout_sec = self.config.claude_timeout_seconds
            timeout_ms = str(int(timeout_sec * 1000)) if timeout_sec > 0 else "86400000"
            cli_env = {
                "API_TIMEOUT_MS": timeout_ms,
                "BASH_DEFAULT_TIMEOUT_MS": "1800000",  # 30 min for bash commands
                "BASH_MAX_TIMEOUT_MS": "7200000",  # 2 hours for long bash commands
            }

            setting_sources = ["project"]
            if self.config.claude_load_global_settings:
                setting_sources = ["project", "user"]
            logger.info(
                "Claude setting sources configured",
                setting_sources=setting_sources,
                load_global_settings=self.config.claude_load_global_settings,
            )

            options = ClaudeAgentOptions(
                max_turns=self.config.claude_max_turns,
                model=self.config.claude_model or None,
                max_budget_usd=budget,
                cwd=str(working_directory),
                allowed_tools=sdk_allowed_tools,
                disallowed_tools=sdk_disallowed_tools,
                cli_path=self.config.claude_cli_path or None,
                include_partial_messages=stream_callback is not None,
                sandbox={
                    "enabled": self.config.sandbox_enabled,
                    "autoAllowBashIfSandboxed": True,
                    "excludedCommands": self.config.sandbox_excluded_commands or [],
                },
                system_prompt=base_prompt,
                setting_sources=setting_sources,
                stderr=_stderr_callback,
                max_buffer_size=10
                * 1024
                * 1024,  # 10MB — prevent overflow on large sessions
                env=cli_env,
                permission_mode=self.config.claude_permission_mode or None,
            )

            # Pass MCP server configuration if enabled
            if self.config.enable_mcp and self.config.mcp_config_path:
                options.mcp_servers = self._load_mcp_config(self.config.mcp_config_path)
                logger.info(
                    "MCP servers configured",
                    mcp_config_path=str(self.config.mcp_config_path),
                )

            # Register PreToolUse hook for AskUserQuestion if we have
            # Telegram context — intercepts the tool call and routes
            # questions through Telegram inline keyboards.
            if telegram_context is not None and not plan_mode:
                from ..bot.features.interactive_questions import (
                    TelegramContext,
                    make_ask_user_hook,
                )

                # telegram_context comes in as a dict from the orchestrator
                if isinstance(telegram_context, dict):
                    tg_ctx = TelegramContext(
                        bot=telegram_context.get("bot"),
                        chat_id=telegram_context.get("chat_id"),
                        user_id=telegram_context.get("user_id"),
                        thread_id=telegram_context.get("thread_id"),
                    )
                else:
                    tg_ctx = telegram_context

                ask_hook = make_ask_user_hook(tg_ctx)
                options.hooks = {
                    "PreToolUse": [
                        HookMatcher(
                            matcher="AskUserQuestion",
                            hooks=[ask_hook],
                        )
                    ],
                }
                logger.info("AskUserQuestion hook registered for Telegram")

            # Wire can_use_tool callback for preventive tool validation
            # Skip entirely when SAFE_MODE=off
            if self.security_validator and self.config.safe_mode:
                options.can_use_tool = _make_can_use_tool_callback(
                    security_validator=self.security_validator,
                    working_directory=working_directory,
                    approved_directory=self.config.approved_directory,
                )

            # Build custom tools list for this session
            custom_tools = []
            if self.config.enable_custom_tools:
                custom_tools = self._build_custom_tools_list()
                logger.info(
                    "Custom tools enabled",
                    tools=[t.name for t in custom_tools],
                )

            # Resume previous session if we have a session_id
            if session_id and continue_session:
                options.resume = session_id
                logger.info(
                    "Resuming previous session",
                    session_id=session_id,
                )

            # Collect messages via ClaudeSDKClient
            messages: List[Message] = []
            interrupted = False

            async def _run_client() -> None:
                client = ClaudeSDKClient(options)
                logger.info(
                    "CLI process starting",
                    cwd=str(working_directory),
                    session_id=session_id,
                    cli_start_count=self._cli_start_count,
                    global_cli_count=ClaudeSDKManager._global_cli_start_count,
                )
                try:
                    await client.connect()
                    logger.info("CLI process connected")

                    if images:
                        content_blocks: List[Dict[str, Any]] = []
                        for img in images:
                            if not isinstance(img, dict):
                                logger.warning(
                                    "Skipping invalid image payload",
                                    payload_type=type(img).__name__,
                                )
                                continue
                            image_data = img.get("data")
                            if not image_data:
                                logger.warning("Skipping image payload without data")
                                continue
                            media_type = img.get("media_type", "image/png")
                            content_blocks.append(
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": image_data,
                                    },
                                }
                            )
                        content_blocks.append({"type": "text", "text": prompt})

                        if len(content_blocks) == 1:
                            await client.query(prompt)
                            return

                        multimodal_msg = {
                            "type": "user",
                            "message": {
                                "role": "user",
                                "content": content_blocks,
                            },
                        }

                        async def _multimodal_prompt() -> AsyncIterator[Dict[str, Any]]:
                            yield multimodal_msg

                        await client.query(_multimodal_prompt())
                    else:
                        await client.query(prompt)

                    null_result_continues = 0
                    max_null_result_continues = 3

                    async for raw_data in client._query.receive_messages():
                        if raw_data is None:
                            logger.warning(
                                "Skipping empty raw message from Claude SDK stream"
                            )
                            continue
                        try:
                            message = parse_message(raw_data)
                        except MessageParseError as e:
                            logger.debug(
                                "Skipping unparseable message",
                                error=str(e),
                            )
                            continue

                        messages.append(message)

                        # Break on ResultMessage only when it contains final text.
                        # Some CLI versions may emit a ResultMessage with result=None
                        # before later assistant text/events arrive.
                        if isinstance(message, ResultMessage):
                            result_preview = getattr(message, "result", None)
                            logger.info(
                                "Received ResultMessage",
                                session_id=getattr(message, "session_id", "unknown"),
                                result=(
                                    str(result_preview)[:100]
                                    if result_preview is not None
                                    else None
                                ),
                            )
                            if result_preview is not None:
                                break
                            if null_result_continues < max_null_result_continues:
                                null_result_continues += 1
                                logger.warning(
                                    "ResultMessage returned no text; sending continue",
                                    continue_count=null_result_continues,
                                    max_continues=max_null_result_continues,
                                )
                                try:
                                    await client.query("continue")
                                except CLIConnectionError as exc:
                                    logger.warning(
                                        "CLI process died during continue request, breaking loop",
                                        error=str(exc),
                                        messages_collected=len(messages),
                                    )
                                    break
                                continue
                            logger.warning(
                                "ResultMessage returned no text after continue limit",
                                max_continues=max_null_result_continues,
                            )
                            break

                        # Handle streaming callback
                        if stream_callback:
                            try:
                                await self._handle_stream_message(
                                    message, stream_callback
                                )
                            except Exception as callback_error:
                                logger.warning(
                                    "Stream callback failed",
                                    error=str(callback_error),
                                    error_type=type(callback_error).__name__,
                                )

                        # DO NOT break on ResultMessage — the CLI process may
                        # still be sending post-result events (session IDs,
                        # hook outputs, tool results). Let the stream exhaust
                        # naturally when the CLI process exits on its own.
                finally:
                    # Cancel any pending questions on session end
                    if telegram_context is not None:
                        from ..bot.features.interactive_questions import cancel_pending

                        if isinstance(telegram_context, dict):
                            cancel_pending(
                                telegram_context.get("user_id"),
                                telegram_context.get("chat_id"),
                            )
                        else:
                            cancel_pending(
                                telegram_context.user_id,
                                telegram_context.chat_id,
                            )

                    logger.info(
                        "CLI process disconnecting",
                        cli_start_count=self._cli_start_count,
                        messages_collected=len(messages),
                        last_message_type=(
                            type(messages[-1]).__name__ if messages else "none"
                        ),
                    )
                    await client.disconnect()

            # Execute with timeout and retry, racing against optional interrupt
            max_attempts = max(1, self.config.claude_retry_max_attempts)
            last_exc: Optional[BaseException] = None

            for attempt in range(max_attempts):
                # Reset message accumulator each attempt so that a failed attempt
                # does not pollute the next one with partial/duplicate messages.
                # _run_client() closes over `messages` by reference (late-binding
                # closure), so clearing it here is seen by every new call.
                messages.clear()

                if attempt > 0:
                    delay = min(
                        self.config.claude_retry_base_delay
                        * (self.config.claude_retry_backoff_factor ** (attempt - 1)),
                        self.config.claude_retry_max_delay,
                    )
                    logger.warning(
                        "Retrying Claude SDK command",
                        attempt=attempt + 1,
                        max_attempts=max_attempts,
                        delay_seconds=delay,
                    )
                    await asyncio.sleep(delay)

                run_task = asyncio.create_task(_run_client())

                interrupt_watcher: Optional["asyncio.Task[None]"] = None
                if interrupt_event is not None:

                    async def _cancel_on_interrupt() -> None:
                        nonlocal interrupted
                        await interrupt_event.wait()
                        interrupted = True
                        run_task.cancel()

                    interrupt_watcher = asyncio.create_task(_cancel_on_interrupt())

                # Note: asyncio.TimeoutError is intentionally NOT retried —
                # it reflects a user-configured hard limit.
                try:
                    timeout_val = (
                        self.config.claude_timeout_seconds
                        if self.config.claude_timeout_seconds > 0
                        else None
                    )
                    '''
                    await asyncio.wait_for(
                        asyncio.shield(run_task),
                        timeout=timeout_val,
                    )
                    '''
                    await asyncio.shield(run_task)
                    break  # success — exit retry loop
                except asyncio.CancelledError:
                    if not interrupted:
                        raise
                    # Interrupt cancelled the task — wait for cleanup
                    try:
                        await run_task
                    except asyncio.CancelledError:
                        pass
                    break  # user interrupted — don't retry
                except asyncio.TimeoutError:
                    # Timeout fired but CLI may still be running (e.g., proxy timeout
                    # is shorter than our configured timeout). Wait for CLI to finish
                    # naturally instead of killing it.
                    logger.warning(
                        "Python timeout reached but CLI still running — waiting for completion",
                        configured_timeout=timeout_val,
                    )
                    # Cancel the interrupt watcher BEFORE awaiting run_task.
                    # If we don't, the watcher may fire and cancel run_task while
                    # we're waiting, causing the CLI response to be lost and
                    # replaced with "Interrupted by user".
                    if interrupt_watcher is not None:
                        interrupt_watcher.cancel()
                    try:
                        await run_task
                    except asyncio.CancelledError:
                        pass
                    break  # CLI finished (or was cancelled internally) — collect results
                except CLIConnectionError as exc:
                    if self._is_retryable_error(exc) and attempt < max_attempts - 1:
                        last_exc = exc
                        logger.warning(
                            "Transient connection error, will retry",
                            attempt=attempt + 1,
                            error=str(exc),
                        )
                        continue
                    raise  # non-retryable or attempts exhausted
                finally:
                    if interrupt_watcher is not None:
                        interrupt_watcher.cancel()
            else:
                if last_exc is not None:
                    raise last_exc

            # Extract cost, tools, and session_id from result message
            cost = 0.0
            tools_used: List[Dict[str, Any]] = []
            claude_session_id = None
            result_content = None
            for message in messages:
                if isinstance(message, ResultMessage):
                    cost = getattr(message, "total_cost_usd", 0.0) or 0.0
                    claude_session_id = getattr(message, "session_id", None)
                    message_result = getattr(message, "result", None)
                    if message_result is not None:
                        result_content = message_result

            current_time = asyncio.get_event_loop().time()
            for msg in messages:
                if isinstance(msg, AssistantMessage):
                    msg_content = getattr(msg, "content", [])
                    if msg_content and isinstance(msg_content, list):
                        for block in msg_content:
                            if isinstance(block, ToolUseBlock):
                                tools_used.append(
                                    {
                                        "name": getattr(block, "name", "unknown"),
                                        "timestamp": current_time,
                                        "input": getattr(block, "input", {}),
                                    }
                                )

            # Fallback: extract session_id from StreamEvent messages if
            # ResultMessage didn't provide one (can happen with some CLI versions)
            if not claude_session_id:
                for message in messages:
                    msg_session_id = getattr(message, "session_id", None)
                    if msg_session_id and not isinstance(message, ResultMessage):
                        claude_session_id = msg_session_id
                        logger.info(
                            "Got session ID from stream event (fallback)",
                            session_id=claude_session_id,
                        )
                        break

            # Calculate duration
            duration_ms = int((asyncio.get_event_loop().time() - start_time) * 1000)

            # Use Claude's session_id if available, otherwise fall back
            final_session_id = claude_session_id or session_id or ""

            if claude_session_id and claude_session_id != session_id:
                logger.info(
                    "Got session ID from Claude",
                    claude_session_id=claude_session_id,
                    previous_session_id=session_id,
                )

            # Use ResultMessage.result if available, fall back to message extraction
            if result_content is not None:
                content = str(result_content).strip()
            else:
                content_parts = []
                for msg in messages:
                    if isinstance(msg, AssistantMessage):
                        msg_content = getattr(msg, "content", [])
                        if msg_content and isinstance(msg_content, list):
                            for block in msg_content:
                                if hasattr(block, "text"):
                                    content_parts.append(block.text)
                        elif msg_content:
                            content_parts.append(str(msg_content))
                content = "\n".join(content_parts).strip()

            if not content and tools_used:
                # Detect false completion: tools ran but produced no output
                tool_names = [
                    tool.get("name", "")
                    for tool in tools_used
                    if isinstance(tool.get("name"), str) and tool.get("name")
                ]
                unique_tool_names = list(dict.fromkeys(tool_names))
                tools_summary = ", ".join(unique_tool_names) or "unknown"

                # Check for tool errors in messages
                tool_errors = []
                for msg in messages:
                    msg_type = type(msg).__name__
                    if "ToolResult" in msg_type and getattr(msg, "is_error", False):
                        tool_name = getattr(msg, "tool_name", "unknown")
                        tool_errors.append(f"{tool_name}: {getattr(msg, 'error', '')}")

                if tool_errors:
                    content = (
                        f"⚠️ Task completed with errors:\n"
                        + "\n".join(f"• {e}" for e in tool_errors[:5])
                        + f"\n\nTools used: {tools_summary}"
                    )
                else:
                    # Tools ran but no text output — warn user to verify
                    write_tools = {
                        "Write",
                        "Edit",
                        "create_file",
                        "edit_file",
                    }
                    used_file_tools = any(
                        n in write_tools or n == "Bash" for n in unique_tool_names
                    )
                    if used_file_tools:
                        content = (
                            f"⚠️ Task completed but produced no text output.\n"
                            f"Tools used: {tools_summary}\n"
                            f"Please verify files were created/modified as expected."
                        )
                    else:
                        content = TASK_COMPLETED_MSG.format(tools_summary=tools_summary)

            if (
                not content
                and not tools_used
                and any(isinstance(msg, ResultMessage) for msg in messages)
            ):
                content = (
                    "Claude returned no text output after automatic continue attempts. "
                    "The session has been released. Please retry with more details."
                )

            # PostToolUse hook: log tool usage summary for notification
            if tools_used and stream_callback:
                tool_names = list(
                    dict.fromkeys(t.get("name", "unknown") for t in tools_used)
                )
                logger.info(
                    "PostToolUse: tools used",
                    tools=tool_names,
                    count=len(tool_names),
                    duration_ms=duration_ms,
                )
                # Send tool usage summary via stream callback for notification
                try:
                    summary_update = StreamUpdate(
                        type="system",
                        content=f"Tools used: {', '.join(tool_names)}",
                        metadata={
                            "subtype": "tool_summary",
                            "tools": tool_names,
                            "count": len(tool_names),
                        },
                    )
                    await stream_callback(summary_update)
                except Exception:
                    pass  # Notification is best-effort

            return ClaudeResponse(
                content=content,
                session_id=final_session_id,
                cost=cost,
                duration_ms=duration_ms,
                num_turns=len(
                    [
                        m
                        for m in messages
                        if isinstance(m, (UserMessage, AssistantMessage))
                    ]
                ),
                tools_used=tools_used,
                interrupted=interrupted,
            )

        except asyncio.TimeoutError:
            logger.error(
                "Claude SDK command timed out",
                timeout_seconds=self.config.claude_timeout_seconds,
            )
            raise ClaudeTimeoutError(
                f"Claude SDK timed out after {self.config.claude_timeout_seconds}s"
            )

        except CLINotFoundError as e:
            logger.error("Claude CLI not found", error=str(e))
            error_msg = (
                "Claude Code not found. Please ensure Claude is installed:\n"
                "  npm install -g @anthropic-ai/claude-code\n\n"
                "If already installed, try one of these:\n"
                "  1. Add Claude to your PATH\n"
                "  2. Create a symlink: ln -s $(which claude) /usr/local/bin/claude\n"
                "  3. Set CLAUDE_CLI_PATH environment variable"
            )
            raise ClaudeProcessError(error_msg)

        except ProcessError as e:
            error_str = str(e)
            # Include captured stderr for better diagnostics
            captured_stderr = "\n".join(stderr_lines[-20:]) if stderr_lines else ""
            if captured_stderr:
                error_str = f"{error_str}\nStderr: {captured_stderr}"
            logger.error(
                "Claude process failed",
                error=error_str,
                exit_code=getattr(e, "exit_code", None),
                stderr=captured_stderr or None,
            )
            # Check if the process error is MCP-related
            if "mcp" in error_str.lower():
                raise ClaudeMCPError(f"MCP server error: {error_str}")
            raise ClaudeProcessError(f"Claude process error: {error_str}")

        except CLIConnectionError as e:
            error_str = str(e)
            logger.error("Claude connection error", error=error_str)
            # Check if the connection error is MCP-related
            if "mcp" in error_str.lower() or "server" in error_str.lower():
                raise ClaudeMCPError(f"MCP server connection failed: {error_str}")
            raise ClaudeProcessError(f"Failed to connect to Claude: {error_str}")

        except CLIJSONDecodeError as e:
            logger.error("Claude SDK JSON decode error", error=str(e))
            raise ClaudeParsingError(f"Failed to decode Claude response: {str(e)}")

        except ClaudeSDKError as e:
            logger.error("Claude SDK error", error=str(e))
            raise ClaudeProcessError(f"Claude SDK error: {str(e)}")

        except Exception as e:
            exceptions = getattr(e, "exceptions", None)
            if exceptions is not None:
                # ExceptionGroup from TaskGroup operations (Python 3.11+)
                logger.error(
                    "Task group error in Claude SDK",
                    error=str(e),
                    error_type=type(e).__name__,
                    exception_count=len(exceptions),
                    exceptions=[str(ex) for ex in exceptions[:3]],
                )
                raise ClaudeProcessError(
                    f"Claude SDK task error: {exceptions[0] if exceptions else e}"
                )

            error_text = str(e)
            if "AbortError" in error_text:
                logger.warning(
                    "AskUserQuestion hook aborted in Claude SDK",
                    error=error_text,
                    has_telegram_context=telegram_context is not None,
                )
                raise ClaudeProcessError(
                    "Không gửi được câu hỏi tương tác lên Telegram, vui lòng thử lại"
                )

            logger.exception(
                "Unexpected error in Claude SDK",
                error=error_text,
                error_type=type(e).__name__,
                messages_collected=len(messages) if "messages" in locals() else 0,
                has_telegram_context=telegram_context is not None,
                has_images=bool(images),
            )
            raise ClaudeProcessError(f"Unexpected error: {error_text}")

    async def _handle_stream_message(
        self, message: Message, stream_callback: Callable[[StreamUpdate], None]
    ) -> None:
        """Handle streaming message from claude-agent-sdk."""
        try:
            if isinstance(message, AssistantMessage):
                # Extract content from assistant message
                content = getattr(message, "content", [])
                text_parts = []
                thinking_parts = []
                tool_calls = []

                if content and isinstance(content, list):
                    for block in content:
                        if isinstance(block, ToolUseBlock):
                            tool_calls.append(
                                {
                                    "name": block.name,
                                    "input": block.input,
                                    "id": block.id,
                                }
                            )
                        elif isinstance(block, TextBlock):
                            text_parts.append(block.text)
                        elif isinstance(block, ThinkingBlock):
                            thinking_parts.append(block.thinking)

                if text_parts or thinking_parts or tool_calls:
                    update = StreamUpdate(
                        type="assistant",
                        content=("\n".join(text_parts) if text_parts else None),
                        thinking=(
                            "\n".join(thinking_parts) if thinking_parts else None
                        ),
                        tool_calls=tool_calls if tool_calls else None,
                    )
                    await stream_callback(update)
                elif content:
                    # Fallback for non-list content
                    update = StreamUpdate(
                        type="assistant",
                        content=str(content),
                    )
                    await stream_callback(update)

            elif isinstance(message, StreamEvent):
                event = message.event or {}
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        text = delta.get("text", "")
                        if text:
                            update = StreamUpdate(
                                type="stream_delta",
                                content=text,
                            )
                            await stream_callback(update)

            elif isinstance(message, UserMessage):
                content = getattr(message, "content", "")
                if content:
                    update = StreamUpdate(
                        type="user",
                        content=content,
                    )
                    await stream_callback(update)

        except Exception as e:
            logger.warning("Stream callback failed", error=str(e))

    def _load_mcp_config(self, config_path: Path) -> Dict[str, Any]:
        """Load MCP server configuration from a JSON file.

        The new claude-agent-sdk expects mcp_servers as a dict, not a file path.
        """
        import json

        try:
            with open(config_path) as f:
                config_data = json.load(f)
            return config_data.get("mcpServers", {})
        except (json.JSONDecodeError, OSError) as e:
            logger.error(
                "Failed to load MCP config", path=str(config_path), error=str(e)
            )
            return {}
