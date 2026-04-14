---
phase: 04-recovery-system
plan: 01
type: execute
subsystem: boss/recovery
tags: [recovery, auto-retry, checkpoint-resume, exponential-backoff, race-prevention]
dependency:
  requires: [phase-01 (task-queue), phase-02 (worker-executor), phase-03 (checkpoint, task-status)]
  provides: [RecoveryManager class, _handle_task_failed event handler, auto-retry pipeline]
  affects: [src/boss/__init__.py, tests/unit/test_boss/test_recovery.py]
tech-stack:
  added: []
  patterns: [TDD, event-driven recovery, exponential backoff, strategy pattern]
key-files:
  created:
    - src/boss/recovery.py — RecoveryManager class with full recovery pipeline
    - tests/unit/test_boss/test_recovery.py — 23 unit tests
  modified:
    - src/boss/__init__.py — Added RecoveryManager to exports
decisions:
  - D-01: Recovery triggers ONLY from TaskFailedEvent (not stall detection)
  - D-02: Recovery is fully automatic — no user confirmation
  - D-03: Strategy priority: checkpoint_resume (session_id + turn_count > 0) with force_new=False; fallback force_new=True
  - D-04: Stale guard: session_id exists but turn_count == 0 → fallback force_new=True
  - D-05: Race prevention: status check before retry, aborts if "completed"
  - D-06: Max 3 attempts, exponential backoff 10s/30s/90s, capped at 300s
  - D-07: Attempt-based task IDs prevent race conditions between old/new Claude CLI processes
  - D-10: Recovery logging uses existing task_status_history table (no new migration)
  - D-11: Session freshness validated via TaskStatusRepository (stale > 1hr → fallback)
  - D-12: Anti-spoofing: worker_bot_id validated against AgentRegistry.get_workers()
  - D-13: BossTaskMonitor stall detection is alert-only, NOT recovery trigger
metrics:
  duration_minutes: 1
  tests_created: 23
  tests_passed: 23
  lines_of_code: ~260 (recovery.py)
  lines_of_tests: ~480 (test_recovery.py)
  completed_date: "2026-04-14"
---

# Phase 04 Plan 01: RecoveryManager Summary

## One-liner

Boss-side auto-recovery engine that subscribes to TaskFailedEvent, validates worker identity, selects checkpoint or fallback strategy, applies exponential backoff, and enqueues retry tasks with attempt-based IDs.

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 (TDD) | RecoveryManager core class with _handle_task_failed, retry policy, and race condition prevention | `691dfcc` | `src/boss/recovery.py`, `src/boss/__init__.py`, `tests/unit/test_boss/test_recovery.py` |

## Deviations from Plan

None - plan executed exactly as written.

## Key Implementation Details

### RecoveryManager Architecture

- **Entry point:** `register()` subscribes to `TaskFailedEvent` on EventBus
- **Core method:** `_handle_task_failed(event)` — 11-step recovery pipeline
- **Strategy selection:** `_choose_recovery_strategy(task)` — checkpoint_resume vs fallback_redispatch
- **Session freshness:** `_validate_session_freshness(session_id)` — queries TaskStatusRepository
- **Backoff:** `_calculate_backoff(attempt)` — 10s * 3^(attempt-1), capped at 300s
- **Task IDs:** `_generate_attempt_task_id(original, attempt)` — prevents race conditions
- **Logging:** `_log_recovery_attempt()` — writes to existing `task_status_history` table
- **Notification:** `_notify_user_permanently_failed()` — logs warning (user notification hook)

### Threat Mitigations Applied

| Threat | Mitigation | Location |
|--------|------------|----------|
| T-04-01 Spoofing | Worker identity validated against AgentRegistry.get_workers() | `_handle_task_failed` step 1 |
| T-04-02 Tampering | Race check: `task.status == "completed"` aborts recovery | `_handle_task_failed` step 3 |
| T-04-04 DoS | Hard retry limit (max_retries=3) with early return | `_handle_task_failed` step 4 |
| T-04-05 EoP | Session freshness via TaskStatusRepository (>1hr → fallback) | `_handle_task_failed` step 6 |

### Test Coverage (23 tests)

- Backoff calculation: 6 tests (attempt 1-4, high attempt cap, custom params)
- Attempt task ID: 2 tests (attempt 1 and 2)
- Anti-spoofing: 2 tests (unknown worker aborts, valid worker proceeds)
- Race condition: 1 test (completed task aborts)
- Retry limit: 1 test (max retries exceeded aborts)
- Strategy selection: 4 tests (checkpoint resume, no session, turn_count==0, no metadata)
- Session freshness: 3 tests (fresh passes, stale fails, no history)
- Register: 1 test (subscribes to TaskFailedEvent)
- Full flow: 3 tests (checkpoint resume, fallback, nonexistent task)

## Self-Check: PASSED

- `src/boss/recovery.py` — confirmed created
- `src/boss/__init__.py` — confirmed RecoveryManager exported
- `tests/unit/test_boss/test_recovery.py` — confirmed 23/23 tests pass
- Commit `691dfcc` — confirmed exists
