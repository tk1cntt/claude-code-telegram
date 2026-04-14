"""Worker execution engine with dual-layer timeout and concurrency control.

Provides WorkerExecutor which receives task data directly from TaskDispatcher,
executes it via ClaudeIntegration with timeout safety, and publishes structured
results to the shared EventBus.
"""

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional

import structlog

from ...events.types import TaskCompletedEvent, TaskFailedEvent
from ...storage.repositories import TaskQueueRepository

from .checkpoint import CheckpointManager
from .status_reporter import TaskStatusReporter

if TYPE_CHECKING:
    from ...claude.facade import ClaudeIntegration
    from ...claude.sdk_integration import ClaudeResponse
    from ...events.bus import EventBus
    from ...storage.facade import Storage

logger = structlog.get_logger()


class TaskCancelledError(Exception):
    """Raised when an active task is cancelled for recovery."""

    pass


class HeartbeatTimeoutError(Exception):
    """Raised when a task goes silent for longer than the heartbeat threshold."""

    pass


class WorkerExecutor:
    """Executes tasks received from TaskDispatcher with timeout and concurrency safety.

    Dual-layer timeout:
      - Layer 1 (Heartbeat): kills task only after N seconds of no activity
      - Layer 2 (Hard ceiling): total execution time safety net

    Concurrency is limited via asyncio.Semaphore per executor instance.
    """

    def __init__(
        self,
        claude_integration: "ClaudeIntegration",
        event_bus: "EventBus",
        bot_id: str,
        approved_directory: str,
        storage: "Storage",
        heartbeat_timeout: int = 120,
        max_total_timeout: int = 14400,
        max_concurrent_tasks: int = 1,
        worker_bot: Optional[Any] = None,
    ) -> None:
        """Initialize WorkerExecutor.

        Args:
            claude_integration: Claude Code facade for task execution.
            event_bus: Shared EventBus for publishing results.
            bot_id: This worker's bot identifier.
            approved_directory: Path where Claude Code is allowed to run.
            storage: Storage facade for task queue repository access.
            heartbeat_timeout: Seconds of no activity before killing task (Layer 1).
            max_total_timeout: Hard ceiling on total execution time in seconds (Layer 2).
            max_concurrent_tasks: Maximum concurrent task executions.
            worker_bot: ClaudeCodeBot instance for status reporting (optional).
        """
        self._claude_integration = claude_integration
        self._event_bus = event_bus
        self._bot_id = bot_id
        self._approved_directory = approved_directory
        self._storage = storage
        self._heartbeat_timeout = heartbeat_timeout
        self._max_total_timeout = max_total_timeout
        self._max_concurrent_tasks = max_concurrent_tasks
        self._semaphore = asyncio.Semaphore(max_concurrent_tasks)
        self._task_queue_repo: TaskQueueRepository = storage.task_queue
        self._last_activity: float = time.monotonic()
        self._worker_bot = worker_bot
        # Active execution tasks: task_id -> asyncio.Task
        self._active_execution_tasks: Dict[str, asyncio.Task] = {}
        # Tasks being cancelled for recovery (skip failure event)
        self._cancelling_tasks: set = set()

    async def cancel_active_task(self, task_id: str) -> bool:
        """Cancel a running task by task_id.

        Called by RecoveryManager before re-dispatching a retry to ensure
        the old Claude CLI process is killed and no orphaned processes remain.

        Args:
            task_id: The task to cancel.

        Returns:
            True if a task was found and cancelled, False otherwise.
        """
        exec_task = self._active_execution_tasks.pop(task_id, None)
        if exec_task is None:
            logger.debug(
                "No active task to cancel",
                task_id=task_id,
                bot_id=self._bot_id,
            )
            return False

        if not exec_task.done():
            # Mark as cancelling so execute() skips failure event
            self._cancelling_tasks.add(task_id)
            exec_task.cancel()
            logger.info(
                "Active task cancellation requested for recovery",
                task_id=task_id,
                bot_id=self._bot_id,
            )
        return True

    async def get_checkpoint_data(
        self, task_id: str
    ) -> Optional[Dict[str, Any]]:
        """Read checkpoint data for a task from the persistent queue.

        Returns metadata dict containing turn_count, last_tool,
        files_modified, and session_id — used by RecoveryManager to
        decide whether checkpoint resume is viable.

        Args:
            task_id: The task to read checkpoint data for.

        Returns:
            Dict with checkpoint data, or None if task not found.
        """
        task = await self._task_queue_repo.get_task(
            task_id, bot_id=self._bot_id
        )
        if task is None:
            return None

        metadata = task.metadata or {}
        checkpoint: Dict[str, Any] = {
            "turn_count": metadata.get("turn_count", 0),
            "last_tool": metadata.get("last_tool", ""),
            "files_modified": metadata.get("files_modified", []),
            "session_id": task.session_id,
            "status": task.status,
            "retry_count": task.retry_count,
        }
        return checkpoint

    async def execute(self, task_data: dict) -> None:
        """Execute a single task with timeout and concurrency control.

        Flow:
          1. Extract task_id and validate presence.
          2. Anti-spoofing: verify task exists in TaskQueueRepository.
          3. Acquire concurrency semaphore.
          4. Run with dual-layer timeout.
          5. Publish TaskCompletedEvent or TaskFailedEvent.
          6. Update task status in persistent queue.

        Args:
            task_data: Dict containing task_id, description, callback_chat_id,
                       and optional parent_task_id.
        """
        task_id = task_data.get("task_id")
        if not task_id:
            logger.warning(
                "Task data missing task_id, skipping execution",
                bot_id=self._bot_id,
            )
            return

        description = task_data.get("description", "")
        callback_chat_id = task_data.get("callback_chat_id", 0)
        parent_task_id = task_data.get("parent_task_id")

        # Anti-spoofing: verify task exists in persistent queue before executing
        task = await self._task_queue_repo.get_task(task_id, bot_id=self._bot_id)
        if task is None:
            logger.warning(
                "Task not found in queue — possible spoofing",
                task_id=task_id,
                bot_id=self._bot_id,
            )
            return

        # Recovery metadata: session_id and force_new from retry dispatch
        session_id = task_data.get("session_id")
        force_new = task_data.get("force_new", True)

        # Status reporter state (shared with TaskStatusReporter via dict reference)
        status_state: Dict[str, Any] = {
            "phase": "starting",
            "tool_name": "",
            "files_modified": [],
            "session_id": session_id,
            "task_id": task_id,
        }

        # Start TaskStatusReporter as independent asyncio.Task
        status_reporter: Optional[TaskStatusReporter] = None
        if self._worker_bot is not None and callback_chat_id:
            status_reporter = TaskStatusReporter(
                worker_bot=self._worker_bot,
                task_id=task_id,
                boss_chat_id=callback_chat_id,
                status_interval=30,
                event_bus=self._event_bus,
                bot_id=self._bot_id,
                status_state=status_state,
            )
            await status_reporter.start()

        async with self._semaphore:
            # Register in active tasks for Phase 4 recovery cancellation
            exec_task = asyncio.current_task()
            if exec_task is not None:
                self._active_execution_tasks[task_id] = exec_task

            if session_id and not force_new:
                logger.info(
                    "Resuming task from checkpoint",
                    task_id=task_id,
                    session_id=session_id,
                )
            # Create CheckpointManager for Phase 4 checkpoint resume
            checkpoint_manager = CheckpointManager(
                task_id=task_id,
                task_queue_repo=self._task_queue_repo,
                bot_id=self._bot_id,
                flush_after_turns=5,
            )

            try:
                workdir = Path(self._approved_directory)
                response = await self._run_with_status_updates(
                    description, workdir, status_state, checkpoint_manager,
                    session_id=session_id, force_new=force_new,
                )

                # Success path
                result = {
                    "success": True,
                    "output": response.content[:4096] if response.content else "",
                    "parent_task_id": parent_task_id,
                    "worker_bot_id": self._bot_id,
                }
                await self._task_queue_repo.mark_completed(
                    task_id, result, bot_id=self._bot_id
                )
                await self._event_bus.publish(
                    TaskCompletedEvent(
                        task_id=task_id,
                        worker_bot_id=self._bot_id,
                        success=True,
                        output=response.content[:4096] if response.content else "",
                        bot_id=self._bot_id,
                    )
                )
                logger.info(
                    "Task completed successfully",
                    task_id=task_id,
                    bot_id=self._bot_id,
                )

            except TaskCancelledError:
                logger.info(
                    "Task cancelled for recovery",
                    task_id=task_id,
                    bot_id=self._bot_id,
                )
                # Do NOT publish TaskFailedEvent — recovery will re-dispatch

            except HeartbeatTimeoutError as e:
                error_msg = (
                    f"Task stalled — no activity for {self._heartbeat_timeout}s"
                )
                logger.warning(
                    error_msg,
                    task_id=task_id,
                    bot_id=self._bot_id,
                )
                await self._task_queue_repo.mark_failed(
                    task_id, bot_id=self._bot_id
                )
                await self._event_bus.publish(
                    TaskFailedEvent(
                        task_id=task_id,
                        worker_bot_id=self._bot_id,
                        error=error_msg,
                        bot_id=self._bot_id,
                    )
                )

            except (asyncio.TimeoutError, Exception) as e:
                if isinstance(e, asyncio.TimeoutError):
                    error_msg = (
                        f"Task exceeded max total time ({self._max_total_timeout}s)"
                    )
                else:
                    error_msg = str(e)

                logger.error(
                    "Task execution failed",
                    task_id=task_id,
                    bot_id=self._bot_id,
                    error=error_msg,
                )
                await self._task_queue_repo.mark_failed(
                    task_id, bot_id=self._bot_id
                )
                await self._event_bus.publish(
                    TaskFailedEvent(
                        task_id=task_id,
                        worker_bot_id=self._bot_id,
                        error=error_msg,
                        bot_id=self._bot_id,
                    )
                )
            except asyncio.CancelledError:
                # Task was cancelled externally (e.g. by RecoveryManager)
                if task_id in self._cancelling_tasks:
                    logger.info(
                        "Task cancelled for recovery — no failure event",
                        task_id=task_id,
                        bot_id=self._bot_id,
                    )
                else:
                    logger.info(
                        "Task cancelled",
                        task_id=task_id,
                        bot_id=self._bot_id,
                    )
                # Do NOT mark as failed or publish TaskFailedEvent
                raise
            finally:
                # Unregister from active execution tasks
                self._active_execution_tasks.pop(task_id, None)
                if status_reporter is not None:
                    await status_reporter.stop()
                # Final checkpoint flush for any remaining buffered data
                try:
                    await checkpoint_manager._flush_sync()
                except Exception:
                    logger.exception(
                        "Final checkpoint flush failed",
                        task_id=task_id,
                    )

    async def _run_with_status_updates(
        self,
        description: str,
        workdir: Path,
        status_state: Dict[str, Any],
        checkpoint_manager: Optional[CheckpointManager] = None,
        session_id: Optional[str] = None,
        force_new: bool = True,
    ) -> "ClaudeResponse":
        """Run task with dual-layer timeout and status state updates.

        Layer 1 — Heartbeat Watcher:
            Background task checks for inactivity every 30s.
            Raises HeartbeatTimeoutError if no activity for heartbeat_timeout seconds.

        Layer 2 — Hard Ceiling:
            Wraps execution in asyncio.wait_for with max_total_timeout.

        Updates status_state from streaming callback for TaskStatusReporter.
        Calls checkpoint_manager.capture() on each tool call if provided.

        When session_id is provided and force_new=False, resumes from an
        existing Claude CLI session (checkpoint resume).

        Returns:
            ClaudeResponse from the SDK execution.
        """
        # Layer 1: Start heartbeat watcher
        heartbeat_task = asyncio.create_task(
            self._heartbeat_watcher(), name=f"heartbeat-{self._bot_id}"
        )

        def _on_stream_chunk(update: object) -> None:
            self._update_activity()
            # Update status state from stream update
            if hasattr(update, "tool_calls") and update.tool_calls:
                tool_names = [tc.get("name", "") for tc in update.tool_calls]
                status_state["tool_name"] = ", ".join(tool_names)
                status_state["phase"] = "executing"
                # Checkpoint: capture tool usage for Phase 4 resume prep
                if checkpoint_manager is not None and tool_names:
                    checkpoint_manager.capture(tool_name=tool_names[0])
            if hasattr(update, "content") and update.content:
                status_state["phase"] = "responding"

        try:
            # Layer 2: Hard ceiling via asyncio.wait_for
            response = await asyncio.wait_for(
                self._run_task_with_callback(
                    description, workdir, _on_stream_chunk,
                    session_id=session_id, force_new=force_new,
                ),
                timeout=self._max_total_timeout,
            )
            # Capture session_id from response
            if response.session_id:
                status_state["session_id"] = response.session_id
                task_id = status_state.get("task_id")
                if task_id:
                    await self._save_session_id(task_id, response.session_id)
                    # Finalize checkpoint with session_id
                    if checkpoint_manager is not None:
                        checkpoint_manager.finalize(response.session_id)
            return response
        finally:
            # Always cancel heartbeat watcher on completion
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass

    async def _run_with_timeout(
        self, description: str, workdir: Path
    ) -> "ClaudeResponse":
        """Backward-compatible wrapper that delegates to _run_with_status_updates."""
        status_state: Dict[str, Any] = {
            "phase": "unknown",
            "tool_name": "",
            "files_modified": [],
            "session_id": None,
            "task_id": "",
        }
        return await self._run_with_status_updates(
            description, workdir, status_state
        )

    async def _heartbeat_watcher(self) -> None:
        """Monitor last activity and raise HeartbeatTimeoutError on stall."""
        while True:
            await asyncio.sleep(30)
            elapsed = time.monotonic() - self._last_activity
            if elapsed > self._heartbeat_timeout:
                raise HeartbeatTimeoutError(
                    f"No activity for {elapsed:.0f}s "
                    f"(threshold: {self._heartbeat_timeout}s)"
                )

    def _update_activity(self) -> None:
        """Update last activity timestamp. Called by streaming callbacks."""
        self._last_activity = time.monotonic()

    async def _run_task(self, description: str, workdir: Path) -> "ClaudeResponse":
        """Execute the task via ClaudeIntegration.

        Uses user_id=0 (system task), force_new=True for fresh sessions.
        Updates _last_activity on each SDK streaming event to drive the
        heartbeat watcher.

        Args:
            description: Task description to send to Claude.
            workdir: Working directory for Claude Code execution.

        Returns:
            ClaudeResponse from the SDK.
        """

        def _on_stream_chunk(update: object) -> None:
            """Streaming callback — update activity heartbeat on each chunk."""
            self._update_activity()

        return await self._run_task_with_callback(
            description, workdir, _on_stream_chunk
        )

    async def _run_task_with_callback(
        self,
        description: str,
        workdir: Path,
        on_stream: Callable[[object], None],
        session_id: Optional[str] = None,
        force_new: bool = True,
    ) -> "ClaudeResponse":
        """Execute the task via ClaudeIntegration with a custom streaming callback.

        Args:
            description: Task description to send to Claude.
            workdir: Working directory for Claude Code execution.
            on_stream: Callback invoked on each streaming update.
            session_id: Claude session ID for checkpoint resume (None for new).
            force_new: Force a new session (False to resume existing session).

        Returns:
            ClaudeResponse from the SDK.
        """
        return await self._claude_integration.run_command(
            prompt=description,
            working_directory=workdir,
            user_id=0,
            session_id=session_id,
            force_new=force_new,
            on_stream=on_stream,
        )

    async def _save_session_id(self, task_id: str, session_id: str) -> None:
        """Persist session_id to task_queue_items for Phase 4 checkpoint resume."""
        try:
            async with self._task_queue_repo.db.get_connection() as conn:
                await conn.execute(
                    "UPDATE task_queue_items SET session_id = ? WHERE id = ? AND bot_id = ?",
                    (session_id, task_id, self._bot_id),
                )
                await conn.commit()
        except Exception:
            logger.exception(
                "Failed to save session_id", task_id=task_id
            )
