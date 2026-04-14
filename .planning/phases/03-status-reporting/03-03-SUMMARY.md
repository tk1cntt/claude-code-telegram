---
phase: "03"
plan: 03
type: execute
wave: 3
status: completed
---

# 03-03 Summary: BossTaskMonitor + Telegram Commands + Inline Keyboards

## What was built

Boss-side task monitoring system with Telegram command interface and interactive failure notifications.

## Files created

- `src/boss/task_monitor.py` — BossTaskMonitor class (152 lines)
- `tests/unit/test_boss/__init__.py` — Test package init
- `tests/unit/test_boss/test_task_monitor.py` — 9 tests for BossTaskMonitor
- `tests/unit/test_boss/test_task_commands.py` — 13 tests for command handlers

## Files modified

- `src/boss/__init__.py` — Exported BossTaskMonitor
- `src/boss/result_handler.py` — InlineKeyboard on task failure (from Wave 1, confirmed working)
- `src/boss/task_dispatcher.py` — _notify_user accepts reply_markup (from Wave 1)
- `src/bot/orchestrator.py` — Added 4 command handlers + 1 callback handler + command menu entries

## Features implemented

### BossTaskMonitor
- `register()` — subscribes to TaskStatusEvent on EventBus
- `_handle_task_status_event()` — validates worker_bot_id (anti-spoofing), stores status in DB
- `detect_stalled_tasks()` — finds tasks with no status update > 120 seconds
- `get_task_status(task_id)` — returns latest status for a task
- `get_recent_tasks_status(limit)` — returns recent status entries

### Telegram Commands
- `/tasks` — lists active and queued task counts
- `/task_status {task_id}` — detailed status with worker, phase, tool, elapsed time, session_id
- `/retry {task_id}` — marks task for retry
- `/cancel {task_id}` — cancels active task (marks failed, cancels timeout)

### Callback Handlers
- `status_retry:{task_id}` — re-enqueues failed task for retry
- `status_cancel:{task_id}` — cancels task
- `status_details:{task_id}` — shows full task details

### Integration
- Commands registered in `_register_agentic_handlers()`
- Callback handler pattern: `^status_(retry|cancel|details):`
- Commands added to `get_bot_commands()` for Telegram menu
- TaskDispatcher._notify_user accepts `reply_markup` for inline keyboards
- ResultHandler sends InlineKeyboardMarkup on failure with Retry/Cancel/Details buttons

## Test results

- 22 tests pass (9 monitor + 13 commands)
- 151 total tests pass (including storage, events, worker)
- No regressions

## MyPy status

No new errors introduced in modified files. Pre-existing errors unchanged.

## Verification checklist

- [x] BossTaskMonitor class created in src/boss/task_monitor.py
- [x] BossTaskMonitor.register() subscribes to TaskStatusEvent
- [x] Anti-spoofing validates worker_bot_id against AgentRegistry
- [x] Status stored in task_status_history via TaskStatusRepository
- [x] detect_stalled_tasks() finds tasks with no update > 120 seconds
- [x] /tasks command lists active and queued tasks
- [x] /task_status {task_id} shows detailed task status
- [x] Inline keyboard [Retry] [Cancel] on failed task notifications (ResultHandler)
- [x] /task_status shows inline keyboard when task is active/stalled
- [x] status_retry: callback handler implemented
- [x] status_cancel: callback handler implemented
- [x] status_details: callback handler implemented
- [x] TaskDispatcher._notify_user accepts optional reply_markup
- [x] BossTaskMonitor exported from src/boss/__init__.py
- [x] All existing tests pass (no regressions)
