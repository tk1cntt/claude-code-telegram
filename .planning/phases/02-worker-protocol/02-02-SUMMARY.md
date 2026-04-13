---
phase: "02-worker-protocol"
plan: "02"
subsystem: worker-protocol
tags: [worker, health-check, lifecycle, multi-bot, telegram]

dependency_graph:
  requires:
    - phase: "02-01"
      provides: worker-execution, result-handling, chat-id-resolution
  provides:
    - worker health monitoring (WorkerHealthMonitor + BossHealthChecker)
    - worker mode routing in ClaudeCodeBot
    - multi-bot startup wiring for worker lifecycle
  affects:
    - status-reporting (Phase 3)
    - recovery-system (Phase 4)

tech-stack:
  added: []
  patterns:
    - worker_mode flag on ClaudeCodeBot for handler routing
    - health check anti-spoofing via JSON prefix validation
    - WorkerExecutor created per-worker during bot instantiation

key-files:
  created:
    - src/bot/worker/health_monitor.py
    - tests/unit/test_worker/test_health_monitor.py
  modified:
    - src/bot/core.py
    - src/bot/manager.py
    - src/bot/worker/__init__.py
    - src/main.py
    - src/boss/task_dispatcher.py

key-decisions:
  - WorkerExecutor created in _create_bot_instance where per-bot ClaudeIntegration is available, avoiding circular dependency
  - worker_executors stored on BotManager instead of passed from main.py, keeping creation collocated with ClaudeIntegration
  - TaskDispatcher accepts optional worker_executors dict for future direct dispatch

patterns-established:
  - Worker handler routing: worker_mode=True bypasses orchestrator, registers only health monitor handler
  - Dependency injection via _inject_deps wrapper for worker handlers

requirements-completed:
  - REQ-02
  - REQ-06
  - REQ-07

metrics:
  duration: ~8min
  completed: "2026-04-13T10:23:00Z"
  tasks_completed: 3
  tasks_total: 3
---

# Phase 02 Plan 02: Worker Lifecycle & Health Check Summary

**Worker lifecycle wiring, health monitoring (WorkerHealthMonitor + BossHealthChecker), and multi-bot startup integration for worker mode**

## Performance

- **Duration:** ~8 min
- **Started:** 2026-04-13T10:14:51Z
- **Completed:** 2026-04-13T10:23:00Z
- **Tasks:** 3
- **Files modified:** 5

## Accomplishments
- WorkerHealthMonitor handles health check replies with structured JSON (bot_id, status, active_tasks, last_task_completed_at)
- BossHealthChecker pings workers periodically via Telegram sendMessage
- ClaudeCodeBot routes to worker handlers when worker_mode=True
- Multi-bot startup creates WorkerExecutor + WorkerHealthMonitor for non-boss bots
- 9 health monitor tests pass with pytest-asyncio auto mode

## Task Commits

1. **Task 1: Create WorkerHealthMonitor and wire worker handlers** - `ec26847` (feat)
2. **Task 2: Wire worker mode into multi-bot startup** - `b74d95e` (feat)
3. **Task 3: Create health monitor tests** - `05c299c` (test)

**Plan metadata:** pending (docs: complete plan)

## Files Created/Modified
- `src/bot/worker/health_monitor.py` - WorkerHealthMonitor + BossHealthChecker classes
- `src/bot/core.py` - worker_mode flag, _register_worker_handlers, _inject_deps, worker routing in _register_handlers
- `src/bot/manager.py` - agent_registry parameter, WorkerExecutor + WorkerHealthMonitor creation for non-boss bots
- `src/bot/worker/__init__.py` - exports for WorkerHealthMonitor and BossHealthChecker
- `src/main.py` - AgentRegistry loading, passed to BotManager
- `src/boss/task_dispatcher.py` - optional worker_executors parameter
- `tests/unit/test_worker/test_health_monitor.py` - 9 tests for health monitoring

## Decisions Made
- WorkerExecutor created inside _create_bot_instance (where per-bot ClaudeIntegration exists) rather than in main.py -- avoids circular dependency between main.py creating executors and manager.py needing them
- worker_executors stored as instance dict on BotManager, populated during bot creation, accessible by reference for future TaskDispatcher integration
- TaskDispatcher accepts optional worker_executors dict but does not yet use it for direct dispatch -- prepared for Phase 3+

## Deviations from Plan

**1. [Rule 3 - Blocking] WorkerExecutor creation location changed**
- **Found during:** Task 2
- **Issue:** Plan specified creating WorkerExecutor dict in main.py _create_multi_bot_application before BotManager, but WorkerExecutor requires per-bot ClaudeIntegration which is only created inside _create_bot_instance. This is a circular dependency.
- **Fix:** Moved WorkerExecutor creation into _create_bot_instance where ClaudeIntegration is already available. Stored in BotManager._worker_executors dict.
- **Files modified:** src/bot/manager.py
- **Verification:** All imports resolve, tests pass
- **Committed in:** b74d95e (part of task 2 commit)

**2. [Rule 2 - Missing functionality] TaskDispatcher needs worker_executors parameter**
- **Found during:** Task 2
- **Issue:** Plan references TaskDispatcher receiving worker_executors for direct dispatch, but constructor had no such parameter
- **Fix:** Added optional worker_executors parameter to TaskDispatcher.__init__
- **Files modified:** src/boss/task_dispatcher.py
- **Committed in:** b74d95e (part of task 2 commit)

---

**Total deviations:** 2 auto-fixed (1 blocking, 1 missing critical)
**Impact on plan:** Both auto-fixes required for correct multi-bot wiring. No scope creep.

## Known Stubs

None -- all created files have fully wired implementations. WorkerExecutor is created per-worker but direct dispatch via worker_executors in TaskDispatcher is prepared (parameter exists, dict populated, but dispatch loop still uses Telegram sendMessage for Phase 02).

## Threat Flags

| Flag | File | Description |
|------|------|-------------|
| threat_flag: anti-spoofing | src/bot/worker/health_monitor.py | WorkerHealthMonitor only responds to messages starting with `{"type": "health_check"` (T-02-06) |

## Verification Results

- `from src.bot.worker import WorkerHealthMonitor, BossHealthChecker` -- PASSED
- `from src.bot.core import ClaudeCodeBot` -- PASSED
- `from src.bot.manager import BotManager` -- PASSED
- WorkerHealthMonitor has handle_message, mark_task_active, mark_task_complete
- BossHealthChecker has start, stop, _health_check_loop
- ClaudeCodeBot has _register_worker_handlers method
- ClaudeCodeBot._register_handlers checks worker_mode and routes accordingly
- 9/9 health monitor tests pass

## Self-Check: PASSED

## Next Phase Readiness
- Worker lifecycle complete: receive (via WorkerExecutor) -> execute -> report (via EventBus) -> idle (via HealthMonitor)
- Health monitoring operational: BossHealthChecker pings, WorkerHealthMonitor replies
- TaskDispatcher prepared for direct dispatch via worker_executors dict
- Ready for Phase 3 (Status Reporting) -- dashboard can consume health data from BossHealthChecker and WorkerHealthMonitor

---
*Phase: 02-worker-protocol*
*Completed: 2026-04-13*
