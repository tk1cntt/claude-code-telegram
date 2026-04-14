# Plan 03-02 Summary — TaskStatusReporter + Worker Wiring + Session_id Capture

## Objective

Implement worker-side TaskStatusReporter (background status reporting via Telegram), wire it into WorkerExecutor.execute(), and capture session_id for Phase 4 checkpoint resume.

## Changes

### `src/bot/worker/status_reporter.py` (170 lines, new file)
- **TaskStatusReporter class** — independent asyncio.Task reporting status every 30s
- `start()` — creates background `_report_loop()` task
- `stop()` — cancels report task gracefully
- `_report_loop()` — sleeps interval, sends status, catches all exceptions (never crashes main task)
- `_send_status()` — first message uses `send_message` (stores message_id), subsequent use `edit_message_text`
- `_build_status()` — reads live state from shared `status_state` dict
- `_format_status()` — emoji-formatted Telegram message (files truncated at 5)
- Publishes `TaskStatusEvent` on EventBus after each successful send

### `src/bot/worker/execution.py` (modified, +70 lines)
- **Added imports**: `TaskStatusReporter`, `CheckpointManager`
- **Added `worker_bot` parameter** to `__init__` — ClaudeCodeBot instance for status reporting
- **Added `_status_state` dict** — shared mutable state between executor and reporter
- **Modified `execute()`** — creates TaskStatusReporter + CheckpointManager, starts before execution, stops in finally block
- **Added `_run_with_status_updates()`** — variant of `_run_with_timeout` that updates status_state from streaming callback (tool_name, phase)
- **Added `_save_session_id()`** — persists session_id to task_queue_items for Phase 4
- **Added `_run_task_with_callback()`** — accepts custom streaming callback, session_id, force_new
- **Session_id capture**: After successful run, stores session_id from response AND finalizes checkpoint
- **Backward compatible**: `_run_with_timeout()` still works with empty status_state

### `tests/unit/test_worker/test_status_reporter.py` (new file)
Tests covering:
- start/stop lifecycle
- First message uses send_message, subsequent use edit_message_text
- Error isolation in _send_status (doesn't crash loop)
- _build_status reads from status_state dict
- TaskStatusEvent published on EventBus
- Formatting with long file list truncates at 5

### `tests/unit/test_worker/test_checkpoint.py` (9 tests, new file from Wave 3)
- CheckpointManager capture/finalize/flush lifecycle

## Test Results

- **74 total Phase 3 tests pass** (status_reporter + checkpoint + execution + task_monitor + task_commands + storage + events)
- **No regressions** — all existing worker, boss, storage tests pass

## Verification Checklist

- [x] TaskStatusReporter class in src/bot/worker/status_reporter.py (170 lines)
- [x] TaskStatusReporter.start() creates asyncio.Task for _report_loop
- [x] TaskStatusReporter.stop() cancels report task gracefully
- [x] First status message uses send_message, subsequent use edit_message_text
- [x] _report_loop catches all exceptions — never crashes main task
- [x] TaskStatusEvent published on EventBus after each status send
- [x] WorkerExecutor.execute() creates, starts, and stops TaskStatusReporter
- [x] Streaming callback updates status_state dict (phase, tool_name)
- [x] session_id from ClaudeResponse saved to task_queue_items table
- [x] _save_session_id handles errors gracefully (does not block task)
- [x] CheckpointManager integrated alongside TaskStatusReporter
- [x] worker_bot parameter added to WorkerExecutor.__init__ (optional, backward compatible)
- [x] All existing worker tests pass
- [x] mypy type check passes on modified files
