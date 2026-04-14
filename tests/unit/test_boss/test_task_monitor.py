"""Tests for BossTaskMonitor."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.boss.task_monitor import BossTaskMonitor
from src.storage.models import TaskStatusHistoryModel

if TYPE_CHECKING:
    from src.events.bus import EventBus


@pytest.fixture
def mock_event_bus() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def mock_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def mock_registry() -> MagicMock:
    reg = MagicMock()
    reg.get_workers.return_value = {"coder": {}, "researcher": {}, "qa": {}}
    return reg


@pytest.fixture
def mock_persistent_queue() -> MagicMock:
    pq = MagicMock()
    pq.get_active_tasks.return_value = {"task_001": "active", "task_002": "active"}
    return pq


@pytest.fixture
def monitor(
    mock_event_bus: AsyncMock,
    mock_repo: AsyncMock,
    mock_registry: MagicMock,
    mock_persistent_queue: MagicMock,
) -> BossTaskMonitor:
    return BossTaskMonitor(
        event_bus=mock_event_bus,
        task_status_repo=mock_repo,
        agent_registry=mock_registry,
        persistent_queue=mock_persistent_queue,
        anomaly_threshold_seconds=120,
        bot_id="default",
    )


class TestBossTaskMonitor:
    """Tests for BossTaskMonitor."""

    def test_register_subscribes_to_event_bus(
        self,
        monitor: BossTaskMonitor,
        mock_event_bus: AsyncMock,
    ) -> None:
        monitor.register()
        mock_event_bus.subscribe.assert_any_call(
            pytest.importorskip("src.events.types").TaskStatusEvent,
            monitor._handle_task_status_event,
        )

    async def test_handle_status_event_valid_worker(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        from src.events.types import TaskStatusEvent

        event = TaskStatusEvent(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            tool_name="Write",
            files_modified=["src/main.py"],
            elapsed_seconds=15.5,
            session_id="sess_abc",
        )

        await monitor._handle_task_status_event(event)

        mock_repo.insert.assert_called_once()
        inserted = mock_repo.insert.call_args[0][0]
        assert isinstance(inserted, TaskStatusHistoryModel)
        assert inserted.task_id == "task_001"
        assert inserted.worker_bot_id == "coder"
        assert inserted.phase == "executing"
        assert inserted.tool_name == "Write"

    async def test_handle_status_event_unknown_worker_rejected(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
    ) -> None:
        from src.events.types import TaskStatusEvent

        event = TaskStatusEvent(
            task_id="task_001",
            worker_bot_id="hacker_bot",
            phase="executing",
        )

        await monitor._handle_task_status_event(event)

        mock_repo.insert.assert_not_called()

    async def test_handle_status_event_unknown_task_rejected(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        from src.events.types import TaskStatusEvent

        # Task not in active tasks
        mock_persistent_queue.get_active_tasks.return_value = {"other_task": "active"}
        mock_repo.get_latest.return_value = None

        event = TaskStatusEvent(
            task_id="unknown_task",
            worker_bot_id="coder",
            phase="executing",
        )

        await monitor._handle_task_status_event(event)

        mock_repo.insert.assert_not_called()

    async def test_detect_stalled_tasks(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        now = datetime.now(UTC)
        stale_timestamp = now - timedelta(seconds=200)

        mock_persistent_queue.get_active_tasks.return_value = {
            "task_001": "active",
            "task_002": "active",
        }

        # task_001 has stale status, task_002 is fresh
        stale_status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            timestamp=stale_timestamp,
        )
        fresh_status = TaskStatusHistoryModel(
            task_id="task_002",
            worker_bot_id="researcher",
            phase="planning",
            timestamp=now - timedelta(seconds=10),
        )

        mock_repo.get_latest.side_effect = lambda task_id, bot_id: (
            stale_status if task_id == "task_001" else fresh_status
        )

        stalled = await monitor.detect_stalled_tasks()

        assert "task_001" in stalled
        assert "task_002" not in stalled

    async def test_detect_stalled_tasks_empty_queue(
        self,
        monitor: BossTaskMonitor,
        mock_persistent_queue: MagicMock,
    ) -> None:
        mock_persistent_queue.get_active_tasks.return_value = {}

        stalled = await monitor.detect_stalled_tasks()
        assert stalled == {}

    async def test_get_task_status_delegates_to_repo(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
    ) -> None:
        expected = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            timestamp=datetime.now(UTC),
        )
        mock_repo.get_latest.return_value = expected

        result = await monitor.get_task_status("task_001")

        mock_repo.get_latest.assert_called_once_with("task_001", "default")
        assert result == expected

    async def test_get_recent_tasks_status_delegates_to_repo(
        self,
        monitor: BossTaskMonitor,
        mock_repo: AsyncMock,
    ) -> None:
        expected = [
            TaskStatusHistoryModel(
                task_id="task_001",
                worker_bot_id="coder",
                phase="executing",
                timestamp=datetime.now(UTC),
            ),
        ]
        mock_repo.get_recent_all.return_value = expected

        result = await monitor.get_recent_tasks_status(limit=5)

        mock_repo.get_recent_all.assert_called_once_with(limit=5, bot_id="default")
        assert result == expected

    async def test_bot_id_isolation(
        self,
        mock_event_bus: AsyncMock,
        mock_repo: AsyncMock,
        mock_registry: MagicMock,
        mock_persistent_queue: MagicMock,
    ) -> None:
        monitor_b = BossTaskMonitor(
            event_bus=mock_event_bus,
            task_status_repo=mock_repo,
            agent_registry=mock_registry,
            persistent_queue=mock_persistent_queue,
            bot_id="bot_b",
        )

        await monitor_b.get_task_status("task_001")
        mock_repo.get_latest.assert_called_with("task_001", "bot_b")
