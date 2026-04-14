# Phase 03: Status Reporting - Context

**Gathered:** 2026-04-14
**Status:** Ready for planning
**Source:** Architectural review (ARCH-REVIEW-task-monitoring-recovery.md)

<domain>
## Phase Boundary

Phase 3 delivers real-time visibility into worker task execution via Telegram Bot API. It does NOT include auto-recovery (that's Phase 4). This phase ensures:
- Workers report status every 30s during task execution
- Boss monitors and stores status history in SQLite
- Users can query task status via Telegram commands
- Failed tasks show inline keyboards for retry/cancel
- All status updates use `edit_message_text` to avoid rate limits
- Status reporter runs as independent asyncio.Task — crash does not kill main task

**Out of scope:** Auto-recovery, checkpoint resume, retry logic (Phase 4)
</domain>

<decisions>
## Implementation Decisions

### Architecture Pattern
- Star topology: Boss <-> Worker only. Workers cannot communicate directly
- All status communication via Telegram Bot API (sendMessage + editMessageText)
- Each worker already has its own Telegram bot instance (4 total: boss, coder, researcher, qa)
- Shared EventBus for internal event propagation
- Shared SQLite database for persistence

### Status Reporting Mechanism
- `TaskStatusReporter` runs as `asyncio.create_task` in WorkerExecutor alongside main task
- Reports every 30 seconds (configurable)
- JSON format: `{type: "task_status", task_id, phase, tool_name, files_modified, elapsed_seconds, session_id}`
- Sends to Boss via `worker_bot.app.bot.send_message()` to `boss_chat_id`
- Uses `edit_message_text` for subsequent updates — track message_id to edit same message
- First status: `send_message`, subsequent: `edit_message_text`

### Database Schema
- New table: `task_status_history` — stores all status updates for audit/query
- New column: `session_id` in `task_queue_items` — prepared for Phase 4 checkpoint resume
- Migration 8: task_status_history table
- Migration 9: ALTER task_queue_items ADD COLUMN session_id

### Event Types
- New event: `TaskStatusEvent` — published when Boss receives status from worker
- Fields: task_id, worker_bot_id, phase, tool_name, files_modified, elapsed_seconds, session_id

### Boss-Side Monitoring
- `BossTaskMonitor` subscribes to `TaskStatusEvent`
- Stores status in `task_status_history` table
- Detects anomalies: no status update > 2 minutes = potential stall
- Provides query API for Telegram commands

### Telegram Commands
- `/tasks` — list all recent tasks with status
- `/task_status {task_id}` — detailed status of specific task
- `/retry {task_id}` — re-enqueue failed task (Phase 4 will auto-retry)
- `/cancel {task_id}` — cancel running task

### Inline Keyboards
- On task failure notification: [🔄 Retry] [❌ Cancel] [📋 Details]
- On `/task_status` response: [🔄 Retry] [❌ Cancel] (if task is failed/stalled)
- Buttons trigger callback handlers that interact with PersistentQueue

### Safety Guarantees
- TaskStatusReporter ONLY reads shared state, never writes
- Uses `asyncio.Lock` if any shared state write is needed
- Independent error handling: reporter exception ≠ task failure
- Anti-spoofing: Boss validates worker_bot_id against AgentRegistry before accepting status
- Telegram message ordering not guaranteed — use timestamps for ordering

### Rate Limit Mitigation
- Status interval: 30 seconds minimum
- `edit_message_text` instead of `send_message` for updates
- Batch status if multiple workers reporting simultaneously
- Telegram limit: 30 msg/sec/bot — well within budget at 2 msg/min per worker

### Claude Session Integration
- Streaming callback captures `session_id` from Claude's ResultMessage
- Session_id stored in task_queue_items for Phase 4 checkpoint resume
- Session tracking does NOT block or affect task execution
</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Core Architecture
- `.planning/research/ARCH-REVIEW-task-monitoring-recovery.md` — 4-step architectural review with adversarial analysis
- `.planning/ROADMAP.md` — Phase 3 goal, success criteria, depends on Phase 1, 2
- `.planning/REQUIREMENTS.md` — REQ-03: Real-time status
- `.planning/STATE.md` — Current project state, accumulated decisions

### Existing Components to Modify/Extend
- `src/bot/worker/execution.py` — WorkerExecutor: add TaskStatusReporter, streaming callback session_id capture
- `src/bot/worker/health_monitor.py` — WorkerHealthMonitor: may extend for status reporting
- `src/boss/task_dispatcher.py` — TaskDispatcher: wire with BossTaskMonitor
- `src/boss/result_handler.py` — ResultHandler: add inline keyboard for failure notifications
- `src/events/types.py` — Add TaskStatusEvent
- `src/storage/database.py` — Migration 8 + 9
- `src/storage/models.py` — TaskStatusHistoryModel, TaskQueueItemModel update
- `src/storage/repositories.py` — TaskStatusRepository
- `src/bot/orchestrator.py` — Telegram command handlers

### Components to Reuse
- `src/boss/persistent_queue.py` — PersistentQueue for task state management
- `src/events/bus.py` — EventBus for event propagation
- `src/config/agent_profile.py` — AgentRegistry for worker validation
- `src/bot/manager.py` — BotManager for accessing worker bot instances
- `src/bot/worker/worker_chat_id.py` — resolve_worker_chat_id for message delivery
</canonical_refs>

<specifics>
## Specific Ideas

### TaskStatusReporter Implementation Pattern
```python
class TaskStatusReporter:
    def __init__(self, worker_bot, task_id, boss_chat_id, status_interval=30):
        self._worker_bot = worker_bot
        self._task_id = task_id
        self._boss_chat_id = boss_chat_id
        self._status_interval = status_interval
        self._status_message_id = None  # For edit_message_text
        self._running = False
        self._report_task = None
    
    async def start(self):
        self._running = True
        self._report_task = asyncio.create_task(self._report_loop())
    
    async def stop(self):
        self._running = False
        if self._report_task:
            self._report_task.cancel()
    
    async def _report_loop(self):
        while self._running:
            await asyncio.sleep(self._status_interval)
            await self._send_status()
    
    async def _send_status(self):
        status = self._build_status_json()
        if self._status_message_id:
            await self._worker_bot.app.bot.edit_message_text(
                chat_id=self._boss_chat_id,
                message_id=self._status_message_id,
                text=self._format_status(status)
            )
        else:
            msg = await self._worker_bot.app.bot.send_message(
                chat_id=self._boss_chat_id,
                text=self._format_status(status)
            )
            self._status_message_id = msg.message_id
```

### Status Message Format (Telegram)
```
📋 Task: task_abc123
⚙️ Worker: coder
🔄 Phase: executing
🔧 Current tool: Write
📁 Files: src/main.py, tests/test_main.py
⏱️ Elapsed: 2m 15s
```

### BossTaskMonitor Anomaly Detection
```python
ANOMALY_THRESHOLD_SECONDS = 120  # 2 minutes without status update

async def detect_stalled_tasks(self):
    now = datetime.now(UTC)
    for task_id, last_status in active_tasks.items():
        elapsed = (now - last_status.timestamp).total_seconds()
        if elapsed > ANOMALY_THRESHOLD_SECONDS:
            await self._flag_stalled(task_id, last_status)
```
</specifics>

<deferred>
## Deferred Ideas

- Auto-recovery with checkpoint resume (Phase 4)
- Session ID reuse for retry (Phase 4)
- RecoveryManager with retry policy (Phase 4)
- Attempt-based task IDs for race condition prevention (Phase 4)
- Orphaned CLI process cleanup (Phase 4)
- Skill-based routing (Phase 5)
- Full audit log + metrics (Phase 6)
</deferred>

---

*Phase: 03-status-reporting*
*Context gathered: 2026-04-14 via Architectural Review*
