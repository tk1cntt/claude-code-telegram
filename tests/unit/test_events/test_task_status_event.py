"""Tests for TaskStatusEvent."""

from src.events.types import (
    AgentResponseEvent,
    TaskCompletedEvent,
    TaskDispatchedEvent,
    TaskFailedEvent,
    TaskQueuedEvent,
    TaskStatusEvent,
)


class TestTaskStatusEvent:
    """Tests for TaskStatusEvent dataclass."""

    def test_task_status_event_defaults(self) -> None:
        event = TaskStatusEvent(task_id="task_001")
        assert event.task_id == "task_001"
        assert event.worker_bot_id == ""
        assert event.phase == ""
        assert event.tool_name == ""
        assert event.files_modified == []
        assert event.elapsed_seconds == 0.0
        assert event.session_id is None
        assert event.bot_id == "default"
        assert event.source == "unknown"
        assert event.event_type == "TaskStatusEvent"

    def test_task_status_event_with_all_fields(self) -> None:
        event = TaskStatusEvent(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            tool_name="Write",
            files_modified=["src/main.py", "src/utils.py"],
            elapsed_seconds=45.5,
            session_id="sess_abc123",
            source="worker",
        )
        assert event.task_id == "task_001"
        assert event.worker_bot_id == "coder"
        assert event.phase == "executing"
        assert event.tool_name == "Write"
        assert event.files_modified == ["src/main.py", "src/utils.py"]
        assert event.elapsed_seconds == 45.5
        assert event.session_id == "sess_abc123"

    def test_task_status_event_bot_id_override(self) -> None:
        event = TaskStatusEvent(task_id="t1", bot_id="boss_bot")
        assert event.bot_id == "boss_bot"
