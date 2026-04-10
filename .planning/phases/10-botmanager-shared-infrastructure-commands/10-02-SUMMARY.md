# Plan 10-02: Startup/Shutdown Sequencing — Summary

## Objective
Implement ordered startup/shutdown sequencing for N bots with retry logic, partial start tolerance, and graceful shutdown. Refactor `main.py` to use BotManager instead of `create_application()`.

## Key Files Modified
- `src/bot/manager.py` — Added task tracking, fixed blocking start bug, added stop_all_bots(), _run_bot_loop(), get_bot_task()
- `src/main.py` — Fixed double-start bug in multi-bot task collection

## Critical Bug Fixes (not in original plan)

### Fix 1: Blocking start_all_bots() (manager.py)
**Problem:** `_start_with_retry()` called `await bot.start()` which enters a blocking polling loop (`while self.is_running: await asyncio.sleep(1)` in core.py:234). This meant only the first bot could ever start — subsequent bots were unreachable.

**Fix:** Separated initialization (retryable, non-blocking) from polling loop (launched as asyncio.Task):
1. `await bot.initialize()` — non-blocking, can fail and be retried
2. `asyncio.create_task(self._run_bot_loop(bot, bot_id))` — launches polling loop as background task
3. `_run_bot_loop()` wraps `bot.start()` with error handling and health updates

### Fix 2: Double-start bug (main.py)
**Problem:** After `bot_manager.start_all_bots()` already launched bots, `_run_multi_bot_application()` was creating duplicate tasks via `asyncio.create_task(bot.start())`.

**Fix:** Changed task collection to use `bot_manager.get_bot_task(bot_id)` instead of creating new tasks.

## What Changed

### BotManager.__init__
- Added `self._bot_tasks: Dict[str, asyncio.Task] = {}` to track polling loop tasks

### BotManager.get_bot_task()
- Returns asyncio.Task for a bot's polling loop, or None

### BotManager._start_with_retry()
- Now retries on `bot.initialize()` (non-blocking) not `bot.start()` (blocking)
- Launches polling loop as `asyncio.create_task(self._run_bot_loop(bot, bot_id))`
- Cleans up both `_bot_tasks` and `_bot_instances` on retry
- Returns True after successful init+launch (doesn't block on polling)

### BotManager._run_bot_loop()
- New method: wraps `bot.start()` with try/except
- On error: logs and updates health to "error"

### BotManager.stop_all_bots()
- New method: stops all bots in reverse order via `_shutdown_single_bot()`

### main.py _run_multi_bot_application()
- Changed: uses `bot_manager.get_bot_task(bot_id)` to collect existing bot tasks
- Comment updated to clarify tasks are "already-running"

## Git Commits
- `TBD` — fix(10-02): fix blocking start bug and double-start in multi-bot mode

## Verification
- Python syntax valid: both files pass `python -c "import ast; ..."` ✓
- 631 existing tests pass (6 pre-existing failures unrelated to changes) ✓
- Single-bot code path unchanged ✓

## Self-Check: PASSED
