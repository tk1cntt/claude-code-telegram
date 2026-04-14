# Wave 3 Summary — Recovery Logging + Integration Tests

## Objective
Wire recovery logging into `task_status_history`, create integration tests for the full recovery flow, and add chaos tests for adversarial scenarios identified in architectural review.

## Changes

### `src/boss/recovery.py` (372 lines, +36 lines)
- **`_log_recovery_attempt()` wired into spoofing detection** (Step 1): Added call before early return when `worker_bot_id` unknown → logs `outcome="aborted_spoofed"`
- **`_log_recovery_attempt()` wired into max retries exhausted** (Step 4): Added call before early return when `retry_count >= max_retries` → logs `outcome="permanently_failed"`
- Pre-existing paths already wired: race condition (`aborted_race`), dispatch (`dispatched`)
- All 4 code paths now log recovery attempts to `task_status_history`

### `src/storage/repositories.py` (+14 lines)
- **`get_latest_by_session()`** — new method on `TaskStatusRepository` to query by `session_id` instead of `task_id`
- **Fixed pre-existing bug**: `_validate_session_freshness()` was passing `session_id` to `get_latest()` which queries by `task_id` — now uses `get_latest_by_session()`

### `tests/unit/test_boss/test_recovery.py` (+1 line)
- Added `get_latest_by_session` mock to fixture for compatibility

### `tests/integration/test_recovery_integration.py` (461 lines, new file)
Integration test suite with 10 tests using real SQLite (temp file), real repositories, real EventBus mock:

| Test | Scenario | Coverage |
|------|----------|----------|
| `test_checkpoint_resume_recovery` | Full flow: session_id + turn_count > 0 → checkpoint resume | REQ-04 |
| `test_fallback_redispatch_recovery` | Full flow: no session_id → fallback force_new=True | REQ-04 |
| `test_max_retries_aborts` | retry_count >= max → permanently_failed, no retry | REQ-04 |
| `test_recovery_aborted_when_task_completed` | Race: task already completed → recovery aborts + logged | T-04-02 |
| `test_recovery_aborted_for_unknown_worker` | Spoofing: unknown worker → recovery aborts + logged | T-04-01 |
| `test_stale_session_fallback` | Stale status (> expiry) → fallback force_new=True | T-04-05 |
| `test_stale_turn_count_zero_fallback` | turn_count == 0 → fallback force_new=True | D-10 |
| `test_recovery_attempt_logged_correctly` | Verify task_status_history format: phase, tool_name, session_id | REQ-04 |
| `test_backoff_timing_increases` | Exponential backoff: 0.1s → 0.3s → 0.9s | REQ-04 |
| `test_cancel_active_task_works` | WorkerExecutor.cancel_active_task() cancels asyncio.Task | REQ-04 |

## Bug Fixed
- **Pre-existing**: `RecoveryManager._validate_session_freshness()` passed `session_id` to `TaskStatusRepository.get_latest()` which queries by `task_id`. Added `get_latest_by_session()` method and fixed the call.

## Test Results
- **Unit tests**: 23/23 pass (`tests/unit/test_boss/test_recovery.py`)
- **Integration tests**: 10/10 pass (`tests/integration/test_recovery_integration.py`)
- **Worker tests**: 28/28 pass (test_execution, test_checkpoint)
- **Total**: 61/61 pass

## Success Criteria
- [x] Recovery logging uses existing `task_status_history` table with `phase="recovery_attempt_N"`
- [x] Recovery logged at all 4 code paths in `_handle_task_failed`: dispatched, aborted_race, aborted_spoofed, permanently_failed
- [x] Integration tests prove full recovery flow: fail → checkpoint strategy selection → retry → complete
- [x] All 5 adversarial scenarios from architectural review have passing tests
- [x] Orphan cleanup works: `cancel_active_task()` stops running task
- [x] RecoveryManager properly registered during boss startup
- [x] No new migrations created (recovery reuses existing schema)
