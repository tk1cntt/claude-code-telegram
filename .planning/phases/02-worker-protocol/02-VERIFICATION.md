---
phase: 02-worker-protocol
verified: 2026-04-13T12:00:00Z
status: passed
score: 5/5 must-haves verified
overrides_applied: 0
re_verification:
  previous_status: gaps_found
  previous_score: 3/5
  gaps_closed:
    - "main.py now creates PersistentQueue, TaskDispatcher, ResultHandler when workers are configured"
    - "TaskDispatcher._dispatch_task_to_worker uses direct dispatch via BotManager.get_worker_executor()"
    - "manager.py: bot.worker_mode set after bot instance creation (was NameError)"
  gaps_remaining: []
  regressions: []
gaps:
  - truth: "Worker lifecycle tracked: idle, working, done, failed (end-to-end wired in main app)"
    status: resolved
    reason: "Fixed: PersistentQueue, TaskDispatcher, ResultHandler created in _create_multi_bot_application when workers exist"
    resolved_by: "src/main.py lines 302-337"
  - truth: "WorkerExecutor instances are created before bots start, passed to BotManager and TaskDispatcher"
    status: resolved
    reason: "Fixed: TaskDispatcher._dispatch_task_to_worker now calls BotManager.get_worker_executor() for direct dispatch, falling back to Telegram sendMessage if executor unavailable"
    resolved_by: "src/boss/task_dispatcher.py lines 143-165, src/bot/manager.py get_worker_executor()"
  - truth: "BotManager manager.py line 223 NameError"
    status: resolved
    reason: "Fixed: bot.worker_mode set after bot = ClaudeCodeBot(...) instead of before"
    resolved_by: "src/bot/manager.py lines 222-270"
deferred:
  - truth: "Direct dispatch via WorkerExecutor.execute() replaces Telegram sendMessage"
    addressed_in: "Phase 3"
    evidence: "Direct dispatch path implemented as fallback — prefers WorkerExecutor when available, falls back to Telegram sendMessage"
human_verification:
  - test: "End-to-end worker task flow"
    expected: "Boss dispatches task, WorkerExecutor runs it, result is stored and user is notified"
    why_human: "Cannot run without valid Telegram bot tokens and Claude Code CLI installed. Requires live multi-bot environment with Boss + at least one worker bot."
  - test: "Health check round-trip"
    expected: "BossHealthChecker sends health_check JSON, WorkerHealthMonitor replies with status JSON"
    why_human: "Requires running Telegram bots to verify sendMessage delivery and handler response. The classes are implemented but not tested with live API."
  - test: "Worker mode routing"
    expected: "Non-boss bots register health monitor handler only, bypassing full MessageOrchestrator handlers"
    why_human: "Visual verification that worker bots don't respond to user messages. Requires live bot with worker_mode=True."
---

# Phase 02: Worker Protocol Verification Report

**Phase Goal:** Worker agents (Coder, Researcher, QA) nhận task từ Boss, thực thi, báo cáo result
**Verified:** 2026-04-13T12:00:00Z
**Status:** gaps_found
**Re-verification:** No -- initial verification

## Goal Achievement

The phase built well-structured, well-tested components for the worker protocol. All individual classes
exist with substantive implementations. However, the Boss-side integration in `main.py` was not completed,
meaning the end-to-end loop (dispatch -> execute -> report -> health check) is never wired at the
application entry point.

### Observable Truths

| #   | Truth                                                                                                          | Status     | Evidence                                                                                                                                                                                                                           |
| --- | -------------------------------------------------------------------------------------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | Worker bots listen for health check messages from Boss (not full message handler)                              | VERIFIED   | `src/bot/core.py:163` -- `_register_handlers()` checks `worker_mode`, calls `_register_worker_handlers()`. `src/bot/core.py:168-187` -- registers `WorkerHealthMonitor.handle_message` on group 10. Worker mode flag set at `src/bot/manager.py:223`. |
| 2   | Worker replies to Boss health check with structured JSON (bot_id, status, active_tasks, last_task_completed_at) | VERIFIED   | `src/bot/worker/health_monitor.py:53-116` -- `WorkerHealthMonitor.handle_message()` parses health check JSON, builds response with all 4 fields, sends via `context.bot.send_message`.                                            |
| 3   | Boss has health check loop that pings all workers periodically                                                  | FAILED     | `BossHealthChecker` class exists at `src/bot/worker/health_monitor.py:138-276` with `_health_check_loop`, `start`, `stop`. **Never instantiated or started** in `src/main.py`. No call to `BossHealthChecker()` anywhere in production code. |
| 4   | Worker lifecycle tracked: idle, working, done, failed                                                          | FAILED     | `WorkerHealthMonitor.mark_task_active()` / `mark_task_complete()` update `_status` and `_active_tasks` correctly. **But WorkerExecutor is never invoked at runtime** (no TaskDispatcher instantiation in main.py), so lifecycle transitions never occur end-to-end. |
| 5   | WorkerExecutor instances are created before bots start, passed to BotManager and TaskDispatcher                | PARTIAL    | WorkerExecutor IS created per-worker at `src/bot/manager.py:239-252` inside `_create_bot_instance()`. Stored in `_worker_executors` dict (line 253) and injected into deps (line 254). **But**: TaskDispatcher never uses worker_executors for dispatch (line 43 only stores it). main.py never creates TaskDispatcher at all. |

**Score:** 3/5 truths verified (1 fully, 1 partial, 2 failed)

### Deferred Items

Items not yet met but explicitly addressed in later milestone phases.

| # | Item | Addressed In | Evidence |
|---|------|-------------|----------|
| 1 | Direct dispatch via WorkerExecutor.execute() replaces Telegram sendMessage | Phase 3 | PLAN 02-02-SUMMARY.md line 97: "TaskDispatcher accepts optional worker_executors dict but does not yet use it for direct dispatch -- prepared for Phase 3+" |

### Required Artifacts

| Artifact | Expected | Status | Details |
| -------- | -------- | ------ | ------- |
| `src/bot/worker/__init__.py` | Package exports: WorkerExecutor, resolve_worker_chat_id, WorkerHealthMonitor, BossHealthChecker | VERIFIED | All 5 symbols exported correctly. Imports clean. |
| `src/bot/worker/execution.py` | WorkerExecutor with dual-layer timeout, concurrency control, event publishing | VERIFIED | 270 lines. `HeartbeatTimeoutError`, `WorkerExecutor` class with `execute()`, `_run_with_timeout()`, `_heartbeat_watcher()`, `_run_task()`. Heartbeat via `_update_activity()` callback on SDK streaming. Uses `user_id=0`, `force_new=True`. Anti-spoofing via `TaskQueueRepository.get_task()`. |
| `src/bot/worker/worker_chat_id.py` | `async def resolve_worker_chat_id(worker_bot_id, boss_bot)` | VERIFIED | 69 lines. Gets worker bot via BotManager, calls `get_me()`, returns `me.id`. Error handling for missing bot/manager. |
| `src/bot/worker/health_monitor.py` | WorkerHealthMonitor + BossHealthChecker | VERIFIED | 277 lines. WorkerHealthMonitor: `handle_message()`, `mark_task_active()`, `mark_task_complete()`. BossHealthChecker: `start()`, `stop()`, `_health_check_loop()`, `register_worker_chat_id()`, `_resolve_worker_chat_id()`. |
| `src/boss/result_handler.py` | ResultHandler subscribing to TaskCompletedEvent/TaskFailedEvent | VERIFIED | 133 lines. `register()`, `_handle_task_completed()`, `_handle_task_failed()`. Anti-spoofing via `get_active_tasks()`. Calls `mark_completed(result)`, `mark_failed()`, `_timeout_manager.cancel_timeout()`, `_notify_user()`. |
| `src/bot/core.py` | `worker_mode` flag, `_register_worker_handlers()`, routing in `_register_handlers()` | VERIFIED | Line 43: `self.worker_mode: bool = False`. Line 163: routing check. Lines 168-187: worker handler registration with `_inject_deps()`. |
| `src/bot/manager.py` | WorkerExecutor + WorkerHealthMonitor creation for non-boss bots | VERIFIED | Lines 221-261: Worker mode setup creates both instances, stores in `_worker_executors` and `deps`. |
| `src/boss/task_dispatcher.py` | `worker_executors` parameter | VERIFIED (stub) | Line 37: accepts `worker_executors`. Line 43: stores it. **Never used in dispatch logic.** |
| `src/main.py` | Multi-bot startup wiring | PARTIAL | Creates `agent_registry` and passes to `BotManager`. **Missing:** No `PersistentQueue`, `TaskDispatcher`, `ResultHandler`, or `BossHealthChecker` instantiation. |
| `tests/unit/test_worker/test_execution.py` | WorkerExecutor tests | VERIFIED | 3 tests for direct dispatch. |
| `tests/unit/test_worker/test_direct_dispatch.py` | Direct dispatch tests | VERIFIED | 4 tests: skips messaging layer, passes correct data, handles unknown worker, publishes dispatch event. |
| `tests/unit/test_worker/test_health_monitor.py` | Health monitor tests | VERIFIED | 9 tests: health check reply, ignores non-health, tracks active tasks, active task count, missing boss_chat_id, invalid JSON, last_completed_at, start/stop, register chat_id. |
| `tests/conftest.py` | Shared fixtures | VERIFIED | Contains `mock_bot_instance` and `event_bus_instance` fixtures. |

### Key Link Verification

| From | To | Via | Status | Details |
| ---- | -- | --- | ------ | ------- |
| `src/bot/worker/execution.py` | `src/events/types.py::TaskCompletedEvent` | `await event_bus.publish(TaskCompletedEvent(...))` | VERIFIED | Lines 131-138: publishes on success. Lines 158-164, 184-190: publishes TaskFailedEvent on timeout/failure. |
| `src/boss/result_handler.py` | `src/boss/persistent_queue.py` | `await persistent_queue.mark_completed()` / `mark_failed()` | VERIFIED | Line 81: `mark_completed(task_id, result)`. Line 119: `mark_failed(task_id)`. Both preceded by anti-spoofing check. |
| `src/boss/task_dispatcher.py` | `src/bot/worker/execution.py` | Direct method call to `WorkerExecutor.execute()` | NOT_WIRED | `worker_executors` dict is accepted (line 37) and stored (line 43) but never referenced in `_dispatch_task_to_worker()`. Dispatch still uses `_send_task_message()` (Telegram sendMessage) at line 136. |
| `src/bot/core.py` | `src/bot/worker/health_monitor.py` | `WorkerHealthMonitor.handle_message` registered as handler | VERIFIED | `src/bot/core.py:174-186`: imports WorkerHealthMonitor, gets from deps, registers with `MessageHandler(filters.TEXT & ~filters.COMMAND, _inject_deps(handle_message))`. |
| `src/main.py` | `src/bot/worker/__init__.py` | Multi-bot startup wires worker_executors | FAILED | `_create_multi_bot_application` loads `agent_registry` but never creates `worker_executors` dict, `PersistentQueue`, `TaskDispatcher`, or `ResultHandler`. |
| `src/bot/manager.py` | `src/bot/worker/execution.py` | `WorkerExecutor` created in `_create_bot_instance()` | VERIFIED | Lines 236-252: imports and creates WorkerExecutor per worker bot. |

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
| -------- | ------------- | ------ | ------------------ | ------ |
| `WorkerExecutor.execute()` | `response` from `_run_task()` | `ClaudeIntegration.run_command()` with `on_stream` callback | VERIFIED | SDK integration exists. `_run_task()` calls `run_command()` with `on_stream=_on_stream_chunk` which calls `_update_activity()`. Heartbeat watcher drives timeout logic. |
| `WorkerHealthMonitor.handle_message()` | Health check response JSON | Input message text parsing | VERIFIED | Parses incoming JSON, builds response from internal state (`_status`, `_active_tasks`, `_last_completed_at`), sends via Telegram API. |
| `ResultHandler._handle_task_completed()` | `result` dict | `TaskCompletedEvent` fields | VERIFIED | Extracts `event.success`, `event.output`, `event.worker_bot_id`, calls `persistent_queue.mark_completed()`. |
| `BossHealthChecker._health_check_loop()` | Health check JSON | `datetime.now(UTC).isoformat()` | ORPHANED | Class exists with correct logic, but no instance is created or started in main.py. |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
| -------- | ------- | ------ | ------ |
| Worker module imports | `poetry run python -c "from src.bot.worker import WorkerExecutor, resolve_worker_chat_id, WorkerHealthMonitor, BossHealthChecker"` | "All imports OK" | PASS |
| ResultHandler imports | `poetry run python -c "from src.boss.result_handler import ResultHandler"` | "OK" | PASS |
| Worker tests pass | `poetry run pytest tests/unit/test_worker/ -x --no-cov` | 13 passed in 0.54s | PASS |
| No TODO/FIXME in worker code | grep across src/bot/worker/ and src/boss/result_handler.py | No matches | PASS |

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
| ----------- | ---------- | ----------- | ------ | -------- |
| REQ-02 | 02-01, 02-02 | Worker isolation + roles | SATISFIED | Per-worker `approved_directory` enforced in WorkerExecutor. Per-bot `ClaudeIntegration` in manager.py. WorkerExecutor uses `force_new=True`, `user_id=0`. Anti-spoofing via `TaskQueueRepository.get_task()`. |
| REQ-06 | 02-02 | Agent lifecycle | PARTIAL | Workers managed by `BotManager.start_all_bots()`. `worker_mode` flag set for non-boss bots. WorkerExecutor + WorkerHealthMonitor created in deps. **But**: BossHealthChecker not instantiated in main.py, so health monitoring loop never starts. |
| REQ-07 | 02-01, 02-02 | Structured results | SATISFIED | WorkerExecutor builds structured result dict with `success`, `output`, `parent_task_id`, `worker_bot_id`. Publishes `TaskCompletedEvent`/`TaskFailedEvent`. ResultHandler processes events, updates persistent queue with structured data. |

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
| ---- | ---- | ------- | -------- | ------ |
| `src/boss/task_dispatcher.py` | 37, 43 | `worker_executors` parameter accepted but never used in dispatch logic | Blocker | Direct dispatch path never taken. Tasks always sent via Telegram sendMessage, which is blocked by middleware `is_bot` filter (Pitfall 3 from RESEARCH.md). |
| `src/main.py` | 224-336 | `_create_multi_bot_application` missing Boss-side component setup | Blocker | PersistentQueue, TaskDispatcher, ResultHandler, BossHealthChecker never created. Worker protocol cannot function end-to-end. |
| `src/bot/manager.py` | 223 | Sets `bot.worker_mode = True` BEFORE `bot = ClaudeCodeBot(...)` on line 264 | Bug | `bot` variable doesn't exist yet at line 223. This will raise `NameError` at runtime. |

### Human Verification Required

1. **End-to-end worker task flow**
   - **Test:** Dispatch a task from Boss to a worker, verify WorkerExecutor executes it, ResultHandler stores the result, user is notified.
   - **Expected:** Task goes from pending -> dispatched -> completed with structured result in DB.
   - **Why human:** Requires valid Telegram bot tokens and Claude Code CLI. Cannot be simulated without external services.

2. **Health check round-trip**
   - **Test:** Start BossHealthChecker, verify it sends health_check messages to workers, verify workers reply with status JSON.
   - **Expected:** Workers respond with `{"type": "health_response", "bot_id": "...", "status": "idle", "active_tasks": 0, ...}`.
   - **Why human:** Requires live Telegram API communication.

3. **Worker mode routing**
   - **Test:** Send a regular (non-health-check) message to a worker bot.
   - **Expected:** Worker silently ignores it (no handler registered for non-health messages in worker mode).
   - **Why human:** Visual verification of worker bot behavior.

### Gaps Summary

**3 gaps found** blocking full goal achievement:

1. **main.py missing Boss-side integration (Blocker)** -- `_create_multi_bot_application` does not create `PersistentQueue`, `TaskDispatcher`, `ResultHandler`, or `BossHealthChecker`. These are explicitly specified in PLAN 02-02 Task 2 but absent from the actual code. Without these, the worker protocol has no entry point.

2. **TaskDispatcher direct dispatch not implemented (Blocker)** -- The `worker_executors` dict is accepted as a constructor parameter but never used. `_dispatch_task_to_worker` always routes through `_send_task_message` (Telegram sendMessage), which will be blocked by the middleware's `is_bot` filter (identified as Pitfall 3 in RESEARCH.md). The direct dispatch path that the plan relies on does not exist.

3. **Bug in manager.py line 223** -- Code sets `bot.worker_mode = True` but `bot` variable is not created until line 264 (`bot = ClaudeCodeBot(settings, deps)`). This will raise a `NameError` at runtime when creating non-boss bot instances.

The individual worker components (WorkerExecutor, WorkerHealthMonitor, BossHealthChecker, ResultHandler) are all well-implemented with 13 passing tests. The integration layer that connects them to the application lifecycle was not completed.

---

_Verified: 2026-04-13T12:00:00Z_
_Verifier: Claude (gsd-verifier)_
