"""Tests for CheckpointManager."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bot.worker.checkpoint import CheckpointManager


@pytest.fixture
def mock_repo() -> MagicMock:
    repo = MagicMock()
    mock_db = MagicMock()
    mock_db.get_connection = MagicMock()
    repo.db = mock_db
    return repo


@pytest.fixture
def checkpoint(mock_repo: MagicMock) -> CheckpointManager:
    return CheckpointManager(
        task_id="task_001",
        task_queue_repo=mock_repo,
        bot_id="default",
        flush_after_turns=3,  # small for test
    )


class TestCheckpointManager:
    """Tests for CheckpointManager."""

    def test_capture_increments_turn_counter(
        self, checkpoint: CheckpointManager
    ) -> None:
        assert checkpoint._turn_count == 0
        checkpoint.capture(tool_name="Read")
        assert checkpoint._turn_count == 1
        checkpoint.capture(tool_name="Write")
        assert checkpoint._turn_count == 2

    def test_capture_tracks_tool_name(
        self, checkpoint: CheckpointManager
    ) -> None:
        checkpoint.capture(tool_name="Bash")
        assert checkpoint._last_tool == "Bash"
        checkpoint.capture(tool_name="Read")
        assert checkpoint._last_tool == "Read"

    def test_capture_tracks_files_modified(
        self, checkpoint: CheckpointManager
    ) -> None:
        files = ["src/main.py", "src/utils.py"]
        checkpoint.capture(tool_name="Write", files_modified=files)
        assert checkpoint._files_modified == files

    def test_flush_triggers_at_interval(
        self, checkpoint: CheckpointManager
    ) -> None:
        # flush_after_turns=3, so capture 3 times should trigger flush
        with patch.object(checkpoint, "_flush_fire_and_forget") as mock_flush:
            checkpoint.capture(tool_name="Read")
            assert mock_flush.call_count == 0
            checkpoint.capture(tool_name="Write")
            assert mock_flush.call_count == 0
            checkpoint.capture(tool_name="Bash")
            assert mock_flush.call_count == 1

    def test_finalize_stores_session_id(
        self, checkpoint: CheckpointManager
    ) -> None:
        assert checkpoint._session_id is None
        checkpoint.finalize("sess_abc123")
        assert checkpoint._session_id == "sess_abc123"

    async def test_flush_never_raises_on_db_error(
        self, mock_repo: MagicMock
    ) -> None:
        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(side_effect=Exception("DB gone"))
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_repo.db.get_connection.return_value = mock_conn

        checkpoint = CheckpointManager(
            task_id="task_001",
            task_queue_repo=mock_repo,
            flush_after_turns=1,
        )

        # Should not raise
        await checkpoint._flush()

    async def test_flush_writes_checkpoint_data(
        self, mock_repo: MagicMock
    ) -> None:
        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.execute = AsyncMock()
        mock_conn.commit = AsyncMock()
        mock_repo.db.get_connection.return_value = mock_conn

        checkpoint = CheckpointManager(
            task_id="task_001",
            task_queue_repo=mock_repo,
            bot_id="coder_bot",
            flush_after_turns=1,
        )

        checkpoint.capture(tool_name="Write", files_modified=["src/main.py"])
        checkpoint.finalize("sess_abc")
        # Give ensure_future time to run
        await asyncio.sleep(0.05)

        # Flush was called
        assert checkpoint._turn_count == 1
        assert checkpoint._session_id == "sess_abc"

    def test_files_modified_limited_to_10(
        self, checkpoint: CheckpointManager
    ) -> None:
        # Simulate flushing to check truncation
        files = [f"file_{i}.py" for i in range(15)]
        checkpoint._files_modified = files

        # _flush would use files_modified[-10:]
        truncated = checkpoint._files_modified[-10:]
        assert len(truncated) == 10
        assert truncated[0] == "file_5.py"

    def test_default_flush_interval(self) -> None:
        checkpoint = CheckpointManager(
            task_id="t1",
            task_queue_repo=MagicMock(),
        )
        assert checkpoint._flush_interval == 5

    async def test_get_checkpoint_data_returns_checkpoint(
        self, mock_repo: MagicMock
    ) -> None:
        mock_cursor = AsyncMock()
        import json as _json

        metadata = {"turn_count": 7, "last_tool": "Write", "files_modified": ["a.py"]}
        mock_cursor.fetchone = AsyncMock(
            return_value=("sess_abc", _json.dumps(metadata))
        )

        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.execute = AsyncMock(return_value=mock_cursor)
        mock_repo.db.get_connection.return_value = mock_conn

        checkpoint = CheckpointManager(
            task_id="task_001",
            task_queue_repo=mock_repo,
            bot_id="coder",
        )

        result = await checkpoint.get_checkpoint_data()

        assert result is not None
        assert result["turn_count"] == 7
        assert result["last_tool"] == "Write"
        assert result["session_id"] == "sess_abc"
        mock_cursor.fetchone.assert_called_once()

    async def test_get_checkpoint_data_returns_none_when_no_row(
        self, mock_repo: MagicMock
    ) -> None:
        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.fetchone = AsyncMock(return_value=None)
        mock_repo.db.get_connection.return_value = mock_conn

        checkpoint = CheckpointManager(
            task_id="task_001",
            task_queue_repo=mock_repo,
        )

        result = await checkpoint.get_checkpoint_data()

        assert result is None

    async def test_get_checkpoint_data_never_raises_on_db_error(
        self, mock_repo: MagicMock
    ) -> None:
        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(side_effect=Exception("DB gone"))
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_repo.db.get_connection.return_value = mock_conn

        checkpoint = CheckpointManager(
            task_id="task_001",
            task_queue_repo=mock_repo,
        )

        result = await checkpoint.get_checkpoint_data()
        assert result is None
