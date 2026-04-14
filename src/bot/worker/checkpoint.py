"""Checkpoint manager — persists task execution state to SQLite.

Buffers turn count, tool usage, and modified files during task execution.
Flushes periodically (every N turns) to avoid write contention, with
all DB writes as fire-and-forget so they never block task execution.

Finalized with session_id from ClaudeResponse for Phase 4 checkpoint resume.
"""

import asyncio
import json
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import structlog

if TYPE_CHECKING:
    from ...storage.repositories import TaskQueueRepository

logger = structlog.get_logger()


class CheckpointManager:
    """Buffers and persists task checkpoint data during execution.

    All DB writes are fire-and-forget — failures are logged but never
    raised into the execution path.

    Flushes every `flush_after_turns` turns to avoid SQLite write
    contention during rapid tool calls.
    """

    def __init__(
        self,
        task_id: str,
        task_queue_repo: "TaskQueueRepository",
        bot_id: str = "default",
        flush_after_turns: int = 5,
    ) -> None:
        """Initialize CheckpointManager.

        Args:
            task_id: The task being checkpointed.
            task_queue_repo: Repository for writing checkpoint data.
            bot_id: Multi-bot isolation key.
            flush_after_turns: Flush to DB after this many turns.
        """
        self._task_id = task_id
        self._repo = task_queue_repo
        self._bot_id = bot_id
        self._flush_interval = flush_after_turns
        self._turn_count = 0
        self._session_id: Optional[str] = None
        self._last_tool: str = ""
        self._files_modified: List[str] = []

    def capture(
        self,
        tool_name: str = "",
        files_modified: Optional[List[str]] = None,
    ) -> None:
        """Buffer checkpoint data from streaming callback.

        Increments turn counter and flushes when threshold reached.

        Args:
            tool_name: Name of the tool just called.
            files_modified: List of files modified by the tool.
        """
        self._turn_count += 1
        if tool_name:
            self._last_tool = tool_name
        if files_modified:
            self._files_modified = files_modified

        if self._turn_count % self._flush_interval == 0:
            self._flush_fire_and_forget()

    def finalize(self, session_id: str) -> None:
        """Store session_id and force a final flush.

        Args:
            session_id: Claude session ID from ClaudeResponse.
        """
        self._session_id = session_id
        self._flush_fire_and_forget()

    async def _flush_sync(self) -> None:
        """Synchronous flush for cleanup (e.g. in finally block).

        Awaits the flush directly instead of fire-and-forget,
        so any remaining buffered data is persisted before cleanup.
        """
        await self._flush()

    def _flush_fire_and_forget(self) -> None:
        """Schedule a DB flush as fire-and-forget task.

        Never raises — errors are logged and swallowed.
        """
        try:
            asyncio.ensure_future(self._flush())
        except Exception:
            logger.exception(
                "Failed to schedule checkpoint flush",
                task_id=self._task_id,
            )

    async def _flush(self) -> None:
        """Write buffered checkpoint data to task_queue_items.

        Stores turn_count, last_tool, files_modified in the metadata
        column and session_id if finalized.

        Never raises — errors are logged and swallowed.
        """
        try:
            checkpoint_data = {
                "turn_count": self._turn_count,
                "last_tool": self._last_tool,
                "files_modified": self._files_modified[-10:],
            }
            if self._session_id:
                checkpoint_data["session_id"] = self._session_id

            async with self._repo.db.get_connection() as conn:
                await conn.execute(
                    "UPDATE task_queue_items SET "
                    "session_id = ?, metadata = ? "
                    "WHERE id = ? AND bot_id = ?",
                    (
                        self._session_id,
                        json.dumps(checkpoint_data),
                        self._task_id,
                        self._bot_id,
                    ),
                )
                await conn.commit()
            logger.debug(
                "Checkpoint flushed",
                task_id=self._task_id,
                turns=self._turn_count,
                tool=self._last_tool,
            )
        except Exception:
            logger.exception(
                "Checkpoint flush failed",
                task_id=self._task_id,
            )

    async def get_checkpoint_data(self) -> Optional[Dict[str, Any]]:
        """Read current checkpoint data from the database.

        Returns:
            Dict with turn_count, last_tool, files_modified, session_id,
            or None if no checkpoint data found.
        """
        try:
            async with self._repo.db.get_connection() as conn:
                cursor = await conn.execute(
                    "SELECT session_id, metadata FROM task_queue_items "
                    "WHERE id = ? AND bot_id = ?",
                    (self._task_id, self._bot_id),
                )
                row = await cursor.fetchone()
                if row is None:
                    return None

                session_id = row[0]
                metadata_json = row[1]
                metadata = json.loads(metadata_json) if metadata_json else {}

                return {
                    "turn_count": metadata.get("turn_count", 0),
                    "last_tool": metadata.get("last_tool", ""),
                    "files_modified": metadata.get("files_modified", []),
                    "session_id": session_id,
                }
        except Exception:
            logger.exception(
                "Failed to read checkpoint data",
                task_id=self._task_id,
            )
            return None
