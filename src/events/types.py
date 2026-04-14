"""Concrete event types for the event bus."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .bus import Event


@dataclass
class UserMessageEvent(Event):
    """A message from a Telegram user."""

    user_id: int = 0
    chat_id: int = 0
    text: str = ""
    working_directory: Path = field(default_factory=lambda: Path("."))
    source: str = "telegram"
    bot_id: str = "default"


@dataclass
class WebhookEvent(Event):
    """An external webhook delivery (GitHub, Notion, etc.)."""

    provider: str = ""
    event_type_name: str = ""
    payload: Dict[str, Any] = field(default_factory=dict)
    delivery_id: str = ""
    source: str = "webhook"
    bot_id: str = "default"


@dataclass
class ScheduledEvent(Event):
    """A cron/scheduled trigger."""

    job_id: str = ""
    job_name: str = ""
    prompt: str = ""
    working_directory: Path = field(default_factory=lambda: Path("."))
    target_chat_ids: List[int] = field(default_factory=list)
    skill_name: Optional[str] = None
    source: str = "scheduler"
    bot_id: str = "default"


@dataclass
class AgentResponseEvent(Event):
    """An agent has produced a response to deliver."""

    chat_id: int = 0
    text: str = ""
    parse_mode: Optional[str] = "HTML"
    reply_to_message_id: Optional[int] = None
    source: str = "agent"
    originating_event_id: Optional[str] = None
    bot_id: str = "default"


@dataclass
class TaskQueuedEvent(Event):
    """A new task has been enqueued."""

    task_id: str = ""
    task_type: str = ""
    skill_required: str = ""
    priority: str = "normal"
    source: str = "telegram"
    bot_id: str = "default"


@dataclass
class TaskDispatchedEvent(Event):
    """A task has been dispatched to a worker."""

    task_id: str = ""
    worker_bot_id: str = ""
    bot_id: str = "default"


@dataclass
class TaskCompletedEvent(Event):
    """A task has completed (success or failure)."""

    task_id: str = ""
    worker_bot_id: str = ""
    success: bool = False
    output: str = ""
    jira_issue_key: Optional[str] = None
    bot_id: str = "default"


@dataclass
class TaskFailedEvent(Event):
    """A task has failed."""

    task_id: str = ""
    worker_bot_id: str = ""
    error: str = ""
    bot_id: str = "default"


@dataclass
class TaskStatusEvent(Event):
    """Worker reported task status update."""

    task_id: str = ""
    worker_bot_id: str = ""
    phase: str = ""
    tool_name: str = ""
    files_modified: List[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    session_id: Optional[str] = None
    bot_id: str = "default"
