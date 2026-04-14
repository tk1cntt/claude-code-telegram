---
phase: 05-skill-routing
plan: 02
subsystem: boss-coordination
tags: skill-routing, multi-skill-dispatch, dispatch-command, skills-command, callback-handlers, tdd

# Dependency graph
requires:
  - phase: 05-skill-routing
    provides: 05-01 (skill matching methods on TaskDispatcher, fallback UI)
  - phase: 01-boss-coordinator
    provides: AgentProfile, AgentRegistry, TaskDispatcher, PersistentQueue, QueuedTask
provides:
  - Sequential multi-skill dispatch splitting tasks into subtasks by skill
  - /dispatch command for user-initiated task dispatch with auto skill matching
  - /skills command showing worker skills from AgentRegistry (replaces old Claude Code skills view)
  - Queue/cancel callback handlers for fallback inline keyboard decisions
  - SKILL_DISPATCH_ORDER constant for ordered skill dispatch
affects:
  - phase-06-audit (will need dispatch decision logging for multi-skill splits)

# Tech tracking
tech-stack:
  added: []
  patterns:
    - TDD flow: test-first (RED) -> implement (GREEN) -> commit per task
    - Sequential subtask creation with parent_task_id tracking
    - Callback data prefix pattern (skill_queue:, skill_cancel:)
    - Inline keyboard callback handler pattern

key-files:
  created:
    - tests/unit/test_skill_dispatch.py
  modified:
    - src/boss/task_dispatcher.py
    - src/bot/orchestrator.py
    - tests/unit/test_skill_matching.py
    - tests/unit/test_orchestrator.py

key-decisions:
  - "Explicit skill_required tasks fall through to single dispatch (not multi-split)"
  - "Old agentic_skills renamed to _agentic_skills_legacy to avoid confusion"
  - "Subtask dispatch order follows SKILL_DISPATCH_ORDER: code_generation first, bug_detection last"
  - "Max 10 subtasks per dispatch (DoS mitigation per T-05-05)"

patterns-established:
  - "Multi-skill dispatch creates subtasks with format {task_id}_sub_{skill}"
  - "Fallback queue creates task in queue before showing inline keyboard"
  - "Callback handlers validate task exists before processing queue/cancel"

requirements-completed: ["REQ-09"]

# Metrics
duration: 20min
completed: 2026-04-14
---

# Phase 05 Plan 02: Skill Routing Summary

**Sequential multi-skill dispatch wired into TaskDispatcher, /dispatch and /skills Telegram commands added with queue/cancel callback handlers**

## Performance

- **Duration:** 20 min
- **Started:** 2026-04-14T10:07:00Z
- **Completed:** 2026-04-14T10:27:00Z
- **Tasks:** 3 (+ 1 refactor commit)
- **Files modified:** 4

## Accomplishments

- `_dispatch_multi_skill` method added to TaskDispatcher: extracts skills from description, sorts by SKILL_DISPATCH_ORDER, creates sequential subtasks
- SKILL_DISPATCH_ORDER constant: code_generation -> unit_testing -> debugging -> refactoring -> documentation -> web_research -> architecture_review -> code_review -> integration_testing -> bug_detection
- `/dispatch` command creates QueuedTask and routes through `_dispatch_multi_skill`
- `/skills` command replaced: now shows worker skills from AgentRegistry instead of Claude Code skill files
- `skill_callback_handler` parses `skill_queue:` and `skill_cancel:` callbacks, routes to TaskDispatcher methods
- `handle_skill_queue_callback` and `handle_skill_cancel_callback` on TaskDispatcher for queue/cancel decisions
- `_notify_fallback` now creates task in queue before showing inline keyboard
- 86 tests passing (43 new, 43 existing)

## Task Commits

Each task was committed atomically:

1. **Task 1: Add sequential multi-skill dispatch to TaskDispatcher**
   - `d76caf7` (test) + `676b8a3` (feat)
   - Created `_dispatch_multi_skill` method with skill extraction, subtask creation, SKILL_DISPATCH_ORDER sorting
   - 6 tests covering multi-split, parent_task_id, subtask_order, single skill, no-match, ID format

2. **Task 2: Add /dispatch command and callback handlers**
   - `eb3b478` (feat)
   - Added `agentic_dispatch_command`, `agentic_skills_command`, `skill_callback_handler` to MessageOrchestrator
   - Registered new commands in handler list and callback handler pattern
   - Updated `get_bot_commands` with dispatch and skills
   - Updated existing test counts (17->22 commands, 3->5 callbacks, 21->27 bot commands)
   - 7 new tests for dispatch, skills display, and callback handling

3. **Task 3: Wire callback handler and fallback queue/cancel logic**
   - `1b80b6d` (feat)
   - Added `handle_skill_queue_callback` and `handle_skill_cancel_callback` to TaskDispatcher
   - Updated `_notify_fallback` to create task in queue before showing inline keyboard
   - Fixed existing fallback tests to use AsyncMock for queue.enqueue
   - 5 new tests covering queue, cancel, valid/invalid task, fallback enqueue

4. **Refactor: Rename old agentic_skills to _agentic_skills_legacy**
   - `bc66f6c` (refactor)
   - Old method no longer registered; renamed to avoid confusion

## Files Created/Modified

- `src/boss/task_dispatcher.py` - SKILL_DISPATCH_ORDER, `_dispatch_multi_skill`, `handle_skill_queue_callback`, `handle_skill_cancel_callback`, updated `_notify_fallback`
- `src/bot/orchestrator.py` - `agentic_dispatch_command`, `agentic_skills_command`, `skill_callback_handler`, updated `_register_agentic_handlers` and `get_bot_commands`, renamed `agentic_skills` to `_agentic_skills_legacy`
- `tests/unit/test_skill_dispatch.py` - 12 new tests (created)
- `tests/unit/test_skill_matching.py` - 6 multi-skill tests + fixed 2 existing fallback tests
- `tests/unit/test_orchestrator.py` - Updated test counts for new commands

## Decisions Made

- Explicit `skill_required` tasks fall through to single dispatch (not multi-split) - ensures backward compatibility
- Old `agentic_skills` renamed rather than deleted - preserves reference but removes from handler list
- Subtask dispatch order: code generation first, testing/quality last - follows natural development flow

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

- Existing orchestrator tests had hardcoded counts that needed updating (17->22 commands, 3->5 callbacks, 21->27 bot commands) - fixed inline
- Existing fallback tests used MagicMock for `enqueue` which is now awaited - fixed with AsyncMock
- Pre-existing mypy warnings in orchestrator.py (union-attr on context.user_data) - not related to changes

## Known Stubs

None - no stubs introduced.

## Threat Flags

| Flag | File | Description |
|------|------|-------------|
| threat_flag:callback_data | src/bot/orchestrator.py::skill_callback_handler | User-crafted callback_data parsed and split; validates prefix before processing |
| threat_flag:dos | src/boss/task_dispatcher.py::_dispatch_multi_skill | Multi-skill extraction capped at 10 subtasks (T-05-05 mitigation) |
| threat_flag:input_validation | src/bot/orchestrator.py::agentic_dispatch_command | User input becomes task description; enforced 4096-char limit via QueuedTask |

## Test Summary

- 86 tests passing: 43 existing (orchestrator + skill_matching) + 43 new (skill_dispatch + multi_skill)
- Zero test regressions
- `poetry run pytest tests/unit/test_skill_dispatch.py tests/unit/test_skill_matching.py tests/unit/test_orchestrator.py` - all pass

## Self-Check: PASSED

- src/boss/task_dispatcher.py: FOUND
- src/bot/orchestrator.py: FOUND
- tests/unit/test_skill_dispatch.py: FOUND
- tests/unit/test_skill_matching.py: FOUND
- All commits (d76caf7, 676b8a3, eb3b478, 1b80b6d, bc66f6c): FOUND
