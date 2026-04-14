"""Tests for TaskStatusRepository."""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.storage.database import DatabaseManager
from src.storage.models import (
    TaskQueueItemModel,
    TaskStatusHistoryModel,
)
from src.storage.repositories import (
    TaskQueueRepository,
    TaskStatusRepository,
)


@pytest.fixture
async def db_manager():
    """Create test database manager."""
    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "test.db"
        manager = DatabaseManager(f"sqlite:///{db_path}")
        await manager.initialize()
        yield manager
        await manager.close()


@pytest.fixture
async def status_repo(db_manager):
    """Create task status repository."""
    return TaskStatusRepository(db_manager)


@pytest.fixture
async def task_queue_repo(db_manager):
    """Create task queue repository."""
    return TaskQueueRepository(db_manager)


class TestTaskStatusRepository:
    """Test TaskStatusRepository."""

    async def test_insert_and_get_latest(self, status_repo):
        """Test inserting status and retrieving latest."""
        now = datetime.now(UTC)
        status = TaskStatusHistoryModel(
            task_id="task_001",
            worker_bot_id="coder",
            phase="executing",
            tool_name="Write",
            files_modified=["src/main.py"],
            elapsed_seconds=10.0,
            session_id="sess_abc",
            timestamp=now,
        )

        row_id = await status_repo.insert(status)
        assert row_id is not None
        assert row_id > 0

        latest = await status_repo.get_latest("task_001")
        assert latest is not None
        assert latest.task_id == "task_001"
        assert latest.worker_bot_id == "coder"
        assert latest.phase == "executing"
        assert latest.tool_name == "Write"
        assert latest.files_modified == ["src/main.py"]
        assert latest.elapsed_seconds == 10.0
        assert latest.session_id == "sess_abc"

    async def test_get_by_task_id_returns_ordered(self, status_repo):
        """Test that get_by_task_id returns history ordered DESC by timestamp."""
        now = datetime.now(UTC)
        for i in range(3):
            await status_repo.insert(
                TaskStatusHistoryModel(
                    task_id="task_002",
                    worker_bot_id="coder",
                    phase="executing",
                    timestamp=now + timedelta(seconds=i * 10),
                    tool_name=f"tool_{i}",
                    elapsed_seconds=float(i * 10),
                )
            )

        history = await status_repo.get_by_task_id("task_002", limit=50)
        assert len(history) == 3
        # Should be ordered DESC (most recent first)
        assert history[0].tool_name == "tool_2"
        assert history[1].tool_name == "tool_1"
        assert history[2].tool_name == "tool_0"

    async def test_get_by_task_id_respects_limit(self, status_repo):
        """Test that limit parameter is respected."""
        now = datetime.now(UTC)
        for i in range(5):
            await status_repo.insert(
                TaskStatusHistoryModel(
                    task_id="task_003",
                    worker_bot_id="coder",
                    phase="executing",
                    timestamp=now + timedelta(seconds=i),
                )
            )

        history = await status_repo.get_by_task_id("task_003", limit=2)
        assert len(history) == 2

    async def test_get_latest_returns_none_for_missing_task(self, status_repo):
        """Test that get_latest returns None when task doesn't exist."""
        result = await status_repo.get_latest("nonexistent_task")
        assert result is None

    async def test_insert_without_optional_fields(self, status_repo):
        """Test inserting status with minimal fields."""
        now = datetime.now(UTC)
        status = TaskStatusHistoryModel(
            task_id="task_min",
            worker_bot_id="coder",
            phase="idle",
            timestamp=now,
        )

        row_id = await status_repo.insert(status)
        assert row_id > 0

        latest = await status_repo.get_latest("task_min")
        assert latest is not None
        assert latest.tool_name == ""
        assert latest.files_modified is None
        assert latest.elapsed_seconds == 0.0
        assert latest.session_id is None

    async def test_get_active_tasks_status(self, status_repo):
        """Test getting latest status for each active task."""
        now = datetime.now(UTC)
        # Two statuses for task_001
        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_001",
                worker_bot_id="coder",
                phase="queued",
                timestamp=now - timedelta(minutes=5),
                tool_name="idle",
            )
        )
        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_001",
                worker_bot_id="coder",
                phase="executing",
                timestamp=now,
                tool_name="Write",
            )
        )
        # One status for task_002
        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_002",
                worker_bot_id="researcher",
                phase="executing",
                timestamp=now,
                tool_name="Read",
            )
        )

        active = await status_repo.get_active_tasks_status()
        assert len(active) == 2
        assert active["task_001"].phase == "executing"
        assert active["task_001"].tool_name == "Write"
        assert active["task_002"].phase == "executing"
        assert active["task_002"].tool_name == "Read"

    async def test_cleanup_before(self, status_repo):
        """Test deleting old status records."""
        now = datetime.now(UTC)
        old_ts = now - timedelta(hours=2)
        recent_ts = now - timedelta(minutes=5)

        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_old",
                worker_bot_id="coder",
                phase="executing",
                timestamp=old_ts,
            )
        )
        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_recent",
                worker_bot_id="coder",
                phase="executing",
                timestamp=recent_ts,
            )
        )

        cutoff = now - timedelta(hours=1)
        cleaned = await status_repo.cleanup_before(cutoff)
        assert cleaned == 1

        # Old task should be gone
        assert await status_repo.get_latest("task_old") is None
        # Recent task should remain
        assert await status_repo.get_latest("task_recent") is not None

    async def test_bot_id_isolation(self, status_repo):
        """Test that bot_id scoping prevents cross-bot data leakage."""
        now = datetime.now(UTC)

        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_shared",
                worker_bot_id="coder",
                phase="executing",
                timestamp=now,
                bot_id="bot_a",
            )
        )
        await status_repo.insert(
            TaskStatusHistoryModel(
                task_id="task_shared",
                worker_bot_id="coder",
                phase="executing",
                timestamp=now,
                bot_id="bot_b",
            )
        )

        # Each bot should only see its own data
        result_a = await status_repo.get_latest("task_shared", bot_id="bot_a")
        result_b = await status_repo.get_latest("task_shared", bot_id="bot_b")

        assert result_a is not None
        assert result_a.bot_id == "bot_a"
        assert result_b is not None
        assert result_b.bot_id == "bot_b"


class TestTaskStatusHistoryModel:
    """Test TaskStatusHistoryModel serialization."""

    def test_to_dict_serializes_files_modified(self):
        """Test that to_dict JSON-serializes files_modified."""
        now = datetime.now(UTC)
        model = TaskStatusHistoryModel(
            task_id="t1",
            worker_bot_id="coder",
            phase="executing",
            timestamp=now,
            tool_name="Write",
            files_modified=["src/main.py", "src/utils.py"],
            elapsed_seconds=45.0,
            session_id="sess_abc",
        )

        d = model.to_dict()
        assert d["files_modified"] == '["src/main.py", "src/utils.py"]'
        assert isinstance(d["timestamp"], str)

    def test_to_dict_handles_empty_files(self):
        """Test that to_dict handles None files_modified."""
        now = datetime.now(UTC)
        model = TaskStatusHistoryModel(
            task_id="t1",
            worker_bot_id="coder",
            phase="idle",
            timestamp=now,
        )

        d = model.to_dict()
        assert d["files_modified"] is None

    def test_from_row_parses_json_and_datetime(self):
        """Test that from_row parses JSON files_modified and ISO datetime."""
        now = datetime.now(UTC)
        model = TaskStatusHistoryModel(
            task_id="t1",
            worker_bot_id="coder",
            phase="executing",
            timestamp=now,
            files_modified=["src/a.py"],
        )

        d = model.to_dict()

        # Simulate a dict row from SQLite
        row = type("MockRow", (), {
            "__getitem__": lambda self, key: d[key],
            "keys": lambda self: d.keys(),
        })()

        parsed = TaskStatusHistoryModel.from_row(row)
        assert parsed.files_modified == ["src/a.py"]
        assert parsed.task_id == "t1"
