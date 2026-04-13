# Phase 02: Worker Protocol - Research

**Researched:** 2026-04-13
**Domain:** Telegram multi-bot worker protocol with Claude Code SDK integration
**Confidence:** MEDIUM

## Summary

This phase builds worker bot instances (Coder, Researcher, QA) that receive tasks from the Boss coordinator, execute them via Claude Code SDK in their own approved directories, and report structured results back to the Boss. The foundation is solid: Phase 01 built `TaskDispatcher`, `TaskQueue`, `TaskTimeoutManager`, and `AgentRegistry`. Phase 01b added `PersistentQueue`, `TaskQueueRepository` (14 methods), and event types. Workers leverage ALL of these.

The key architectural pattern is: each worker is a full `ClaudeCodeBot` instance managed by `BotManager`, running its own Telegram polling loop, with per-bot `ClaudeIntegration` instances that execute Claude Code commands in isolated directories. The worker protocol adds a **task reception layer** (listening for `TaskDispatchedEvent` + parsing JSON task messages from Boss) and a **result reporting layer** (executing task via Claude SDK, publishing `TaskCompletedEvent` back to the shared EventBus).

**Primary recommendation:** Implement workers as mode-aware extensions of existing `ClaudeCodeBot` instances with a `worker_mode` flag — when `worker_mode=True`, the bot registers a task message handler instead of user text handlers, subscribes to `TaskDispatchedEvent`, and reports results via EventBus.

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01:** Worker nên nhận task qua `PersistentQueue.dequeue()` + EventBus thay vì chỉ parse Telegram message text — đảm bảo crash recovery và structured communication
- **D-02:** Worker subscribe `TaskDispatchedEvent` từ EventBus để nhận task dispatch notification — clean hơn polling Telegram messages
- **D-03:** Boss vẫn dùng `sendMessage` qua Telegram API để truyền task content cho worker (đã có từ Phase 01), nhưng state tracking dùng persistent queue
- **D-04:** Worker report result dưới dạng JSON structured: `{success, output, artifacts, error}` — matching `TaskCompletedEvent` schema từ Phase 01b
- **D-05:** Boss gọi `mark_completed(task_id, result)` trên `TaskQueueRepository` sau khi nhận result — repository đã có sẵn method này
- **D-06:** Worker failure → Boss gọi `mark_failed(task_id)` — retry_count tự increment trong DB
- **D-07:** Worker cần biết mình đang chạy subtask nào (via `parent_task_id`) — để report context đúng
- **D-08:** Result JSON của worker được lưu vào `result` field của `task_queue_items` table — đã có sẵn schema
- **D-09:** Worker KHÔNG cần Jira credentials — chỉ Boss handle Jira sync qua `JiraSyncService`
- **D-10:** Jira sync trigger từ Boss side sau khi nhận result từ worker — worker không biết về Jira
- **D-11:** Boss ping worker định kỳ qua Telegram `sendMessage`, worker reply với status JSON
- **D-12:** Health check response format: `{bot_id, status, active_tasks, last_task_completed_at}`
- **D-13:** Mỗi worker execute task trong approved directory của mình (từ `config/agent-profiles.yaml` và `AGENT.md`)
- **D-14:** Worker self-validate task thuộc skill scope — reject nếu không match (defense in depth layer 2)

### Claude's Discretion
- Exact Telegram message format cho task dispatch (JSON trong text vs inline keyboard)
- Worker execution timeout per task type (Phase 01 đã có default 3600s cho Boss, worker có thể khác)
- Health check interval frequency
- Error handling detail trong worker execution loop

### Deferred Ideas (OUT OF SCOPE)
- Worker-to-worker communication (Phase 4+ nếu cần)
- Inbound Jira webhook (Jira → Bot sync)
- Circuit breaker cho Jira sync
- Configurable Jira transition IDs per workflow
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-02 | Worker isolation + roles | Worker bots run as separate `ClaudeCodeBot` instances with per-bot `approved_directory`, per-bot `ClaudeIntegration`, and skill self-validation (D-14). Each worker has distinct `bot_id` in SQLite multi-tenant tables. |
| REQ-06 | Agent lifecycle | Workers managed by `BotManager.start_all_bots()` — same lifecycle as Boss: create → initialize → start_polling → health tracking. Workers share `EventBus` for event-driven task dispatch. Health tracked via `BotHealth` entries. |
| REQ-07 | Structured results | `TaskResult` dataclass already exists in `src/boss/task_result.py`. `TaskCompletedEvent` and `TaskFailedEvent` defined in `src/events/types.py`. `parse_task_result()` validates JSON worker replies. |
</phase_requirements>

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `python-telegram-bot` | 22.6 | Telegram Bot API client for all bots | Already used in project, `AIORateLimiter` built-in, `Application` lifecycle management |
| `claude-agent-sdk` | [VERIFIED: via `claude_code_sdk` import] | Claude Code CLI integration for worker execution | Already in project, `ClaudeSDKClient` with async streaming |
| `aiosqlite` | 0.21.0 | Async SQLite for persistent queue | Already in project, shared multi-tenant DB |
| `pydantic` | 2.12.5 | Settings validation (`BotConfig`, `MultiBotConfig`) | Already in project, used for YAML config validation |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `structlog` | 25.5.0 | Structured logging for all worker activity | Already in project — all worker logging must use it |
| `asyncio` | stdlib | Task execution loop, event processing, typing heartbeat | Always — workers are fully async |
| `httpx` | [ASSUMED: transitive] | HTTP client for Claude SDK CLI communication | Used internally by `claude-agent-sdk` |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `python-telegram-bot` | `aiogram` | aiogram has more modern API but project already uses PTB extensively — migration cost too high |
| EventBus for task dispatch | Direct function calls | Direct calls couple boss and worker tightly; EventBus keeps them decoupled and enables future multi-process |
| JSON task messages | Inline keyboards | Inline keyboards add UI complexity; JSON in text is simpler and already implemented in `TaskDispatcher._send_task_message()` |

**Installation:**
```bash
# All dependencies already installed — no new packages needed
poetry install
```

**Version verification:**
```
python-telegram-bot: 22.6 (confirmed via import)
aiosqlite: 0.21.0 (confirmed via import)
structlog: 25.5.0 (confirmed via import)
pydantic: 2.12.5 (confirmed via import)
```

## Architecture Patterns

### Recommended Project Structure
```
src/bot/
├── manager.py             # BotManager — already handles multi-bot lifecycle
├── core.py                # ClaudeCodeBot — extended with worker_mode
├── orchestrator.py        # MessageOrchestrator — extended with worker handlers
├── worker/
│   ├── __init__.py        # Worker package exports
│   ├── task_handler.py    # WorkerTaskHandler — receives task, executes, reports
│   ├── health_monitor.py  # WorkerHealthMonitor — periodic health check replies
│   └── execution.py       # WorkerExecutor — wraps ClaudeIntegration.run_command()
src/boss/
│   ├── task_dispatcher.py # Already dispatches tasks to workers via sendMessage
│   └── result_handler.py  # NEW: Boss-side handler for worker results (TaskCompletedEvent)
src/events/
│   ├── bus.py             # EventBus — already implements pub/sub
│   └── types.py           # TaskDispatchedEvent, TaskCompletedEvent, TaskFailedEvent already defined
```

### Pattern 1: Worker Mode Flag on ClaudeCodeBot
**What:** Add a `worker_mode` parameter to `ClaudeCodeBot` (or a `WorkerBot` subclass) that changes handler registration: instead of user text handlers, it registers a JSON task message handler and subscribes to `TaskDispatchedEvent`.
**When to use:** Preferred approach — reuses existing `ClaudeCodeBot` infrastructure (middleware, auth, rate limiting) while changing only the message routing.

```python
# Conceptual — WorkerBot extends ClaudeCodeBot
class WorkerBot(ClaudeCodeBot):
    """Bot instance configured for worker role."""

    async def initialize(self) -> None:
        await super().initialize()
        # Replace user-facing handlers with task handlers
        self._register_worker_handlers()

    def _register_worker_handlers(self) -> None:
        # Handler for JSON task messages from Boss
        self.app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                self._inject_deps(self._handle_task_message),
            ),
            group=10,
        )
        # Subscribe to task dispatch events
        event_bus = self.deps.get("event_bus")
        if event_bus:
            event_bus.subscribe(
                TaskDispatchedEvent,
                self._handle_task_dispatched_event,
            )
```

**Source:** [VERIFIED: codebase analysis] — `ClaudeCodeBot._register_handlers()` already delegates to `MessageOrchestrator.register_handlers()` which is mode-aware (`agentic_mode` vs `classic_mode`). Adding a third mode (`worker_mode`) follows the existing pattern.

### Pattern 2: EventBus-Driven Task Dispatch
**What:** Boss publishes `TaskDispatchedEvent` → all workers subscribed receive it → matching worker (by `worker_bot_id`) executes the task.
**When to use:** Primary dispatch mechanism per D-02. Complements the `sendMessage` approach (D-03) — EventBus provides structured notification, `sendMessage` provides the task content.

```python
# Worker subscribes to TaskDispatchedEvent
event_bus.subscribe(TaskDispatchedEvent, self._on_task_dispatched)

# Boss publishes after sending sendMessage
await self._event_bus.publish(TaskDispatchedEvent(
    task_id=task.task_id,
    worker_bot_id=worker_id,
    bot_id="boss",
))
```

**Source:** [VERIFIED: `src/events/bus.py`] — EventBus already implements typed subscriptions with `subscribe()`, `publish()`, and `_dispatch()` that runs handlers concurrently with error isolation.

### Pattern 3: Structured Result Reporting
**What:** Worker executes task via `ClaudeIntegration.run_command()`, formats result as JSON, sends to Boss via `sendMessage`, and publishes `TaskCompletedEvent` to shared EventBus.
**When to use:** Always for worker result reporting per D-04 and D-05.

```python
# Worker executes and reports
async def _execute_and_report(self, task_data: dict) -> None:
    task_id = task_data["task_id"]
    description = task_data["description"]
    working_dir = Path(self.settings.approved_directory)

    try:
        response = await self.claude_integration.run_command(
            prompt=description,
            working_directory=working_dir,
            user_id=0,  # System task — no real user
            session_id=None,  # Each task is a fresh session
            force_new=True,
        )

        result = {
            "task_id": task_id,
            "success": not response.is_error,
            "output": response.content[:4096],
            "error": None if not response.is_error else "Task execution error",
        }

        # Send JSON result back to Boss
        boss_chat_id = task_data["callback_chat_id"]
        await self.app.bot.send_message(
            chat_id=boss_chat_id,
            text=json.dumps(result),
        )

        # Publish event for Boss handler
        await self._event_bus.publish(TaskCompletedEvent(
            task_id=task_id,
            worker_bot_id=self.bot_id,
            success=not response.is_error,
            output=response.content[:4096],
            bot_id=self.bot_id,
        ))
    except Exception as e:
        await self._event_bus.publish(TaskFailedEvent(
            task_id=task_id,
            worker_bot_id=self.bot_id,
            error=str(e),
            bot_id=self.bot_id,
        ))
```

**Source:** [VERIFIED: `src/claude/facade.py` lines 33-163] — `ClaudeIntegration.run_command()` already supports all required parameters including `working_directory`, `session_id`, `force_new`.

### Pattern 4: Worker Health Check
**What:** Boss sends periodic health check messages to workers via `sendMessage`. Workers have a handler that matches health check prefix and responds with JSON status.
**When to use:** Periodic health monitoring per D-11 and D-12.

```python
# Boss side — health check loop
HEALTH_CHECK_INTERVAL = 60  # seconds, configurable

async def _health_check_loop(self) -> None:
    while self._running:
        for worker_id in self._registry.get_workers():
            try:
                worker_bot = self._bot_manager.get_bot(worker_id)
                profile = self._registry.get(worker_id)
                if worker_bot and worker_bot.app:
                    health_msg = json.dumps({
                        "type": "health_check",
                        "timestamp": datetime.now(UTC).isoformat(),
                    })
                    await worker_bot.app.bot.send_message(
                        chat_id=profile.metadata.get("worker_chat_id"),
                        text=health_msg,
                    )
            except Exception as e:
                logger.warning("Health check failed", worker_id=worker_id, error=str(e))
        await asyncio.sleep(HEALTH_CHECK_INTERVAL)

# Worker side — health check reply handler
async def _handle_health_check(self, update: Update, context) -> None:
    text = update.message.text.strip()
    if text.startswith('{"type": "health_check"'):
        status = {
            "type": "health_response",
            "bot_id": self.bot_id,
            "status": "running",
            "active_tasks": len(self._active_tasks),
            "last_task_completed_at": self._last_completed_at,
        }
        boss_chat_id = context.bot_data.get("boss_chat_id")
        await context.bot.send_message(chat_id=boss_chat_id, text=json.dumps(status))
```

### Anti-Patterns to Avoid
- **Worker polling the queue:** Workers should NOT poll `PersistentQueue` — they receive tasks via EventBus subscription (D-02) and `sendMessage` from Boss (D-03). Polling adds latency and complexity.
- **Worker direct DB writes:** Workers should NOT write directly to `task_queue_items` — they publish events; the Boss handles `mark_completed`/`mark_failed` (D-05, D-06).
- **Sharing Claude sessions across tasks:** Each worker task should use `force_new=True` and no `session_id` — tasks are independent executions, not continuations.
- **Worker knowing about Jira:** Workers must remain ignorant of Jira integration (D-09, D-10) — Boss handles all Jira sync.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Task message parsing | Custom regex parser | `parse_task_result()` from `src/boss/task_result.py` | Already handles JSON validation, truncation, type checking |
| Worker discovery | Hardcoded bot list | `AgentRegistry.get_workers()` + `find_workers_by_skill()` | Already loads from `agent-profiles.yaml`, supports skill matching |
| Event dispatch | Manual callback chains | `EventBus.publish()` + `EventBus.subscribe()` | Already handles concurrent execution, error isolation, typed subscriptions |
| Task timeout | Custom timer logic | `TaskTimeoutManager` from `src/boss/task_timeout.py` | Already handles asyncio.Task-based timers, cancellation, callbacks |
| Persistent queue | Custom SQLite wrapper | `PersistentQueue` + `TaskQueueRepository` | 14 methods already implemented: enqueue, dequeue, mark_dispatched, mark_completed, mark_failed, reset_all_dispatched_to_pending |
| Bot lifecycle | Manual asyncio.Task management | `BotManager.start_all_bots()` + `_start_with_retry()` | Already handles 3-retry with exponential backoff, health tracking, partial start tolerance |
| Per-bot Claude integration | Single shared ClaudeIntegration | `BotManager._create_bot_instance()` | Already creates per-bot ClaudeIntegration, SessionManager, SDKManager instances |

**Key insight:** The codebase has remarkably complete foundation for worker protocol. Phase 01 and 01b built the entire dispatch infrastructure. Phase 2's job is primarily adding worker-side handlers and connecting the event loop.

## Runtime State Inventory

| Category | Items Found | Action Required |
|----------|-------------|------------------|
| Stored data | `task_queue_items` table has `worker_bot_id`, `status`, `result` columns — all schema supports worker protocol | None — schema already supports all Phase 2 needs |
| Live service config | No external services hold worker config — all config is in `config/multi-bot.yaml` and `config/agent-profiles.yaml` (git-tracked) | None |
| OS-registered state | No OS-level registrations (no systemd, launchd, Windows Task Scheduler) | None |
| Secrets/env vars | Worker bot tokens in `config/multi-bot.yaml` — no renaming needed | None |
| Build artifacts | Poetry managed — no stale artifacts expected | None |

## Common Pitfalls

### Pitfall 1: Worker Chat ID Resolution
**What goes wrong:** `TaskDispatcher._send_task_message()` requires `worker_chat_id` in task metadata (Phase 1 workaround). Without it, dispatch fails silently.
**Why it happens:** Each worker bot has a personal chat with the Boss bot. The `chat_id` for this conversation must be discovered once at startup and cached.
**How to avoid:** On worker startup, the worker bot sends its `chat_id` to the Boss via a registration message. Boss caches `worker_chat_id` in `AgentProfile.approved_directory` metadata or a runtime dictionary.
**Warning signs:** Dispatcher logs "No worker_chat_id in task metadata" — all dispatches fail.

### Pitfall 2: Shared EventBus Across Bot Instances
**What goes wrong:** Each `ClaudeCodeBot` gets its own `ClaudeIntegration`, but they must share a SINGLE `EventBus` instance. If each bot creates its own EventBus, events published by Boss are invisible to workers.
**Why it happens:** `BotManager._create_bot_instance()` already passes `shared_bus` to each bot — this is correct. The risk is in new code that might create a local EventBus.
**How to avoid:** EventBus MUST be a singleton passed from top-level initialization. Never create `EventBus()` inside worker code.
**Warning signs:** Worker subscribes to `TaskDispatchedEvent` but never receives it — Boss published to a different EventBus instance.

### Pitfall 3: Worker Receiving Its Own Messages
**What goes wrong:** Worker bot receives the task message it was sent by Boss and also receives messages from other bots. The middleware already filters `update.effective_user.is_bot` — this blocks ALL bot-originated updates, including legitimate task messages from Boss.
**Why it happens:** `ClaudeCodeBot._create_middleware_handler()` raises `ApplicationHandlerStop` for any update from a bot user (line 211-219 in core.py). This is correct for user-facing bots but BLOCKS worker task messages from Boss.
**How to avoid:** Worker mode must bypass the bot-originated update filter, or use a separate message handler registered at a group that runs before the middleware. Best approach: register the task message handler with a custom filter that ONLY accepts messages from the Boss bot's user ID.
**Warning signs:** Worker never receives task messages from Boss — they are filtered out by middleware.

### Pitfall 4: Telegram Rate Limits on Worker Result Delivery
**What goes wrong:** Multiple workers completing tasks simultaneously may hit Telegram's rate limit (30 messages/second for regular bots, but lower effective limits for the same chat).
**Why it happens:** Workers all send results to the same Boss chat. If 3 workers complete within a second, rate limiting may drop messages.
**How to avoid:** Use `AIORateLimiter` (already configured in `ClaudeCodeBot.initialize()`). Add small random delays between worker result sends. Consider batching results for multi-task completions.
**Warning signs:** `telegram.error.RetryAfter` exceptions in worker logs when sending results.

### Pitfall 5: Claude Session ID Conflicts in Worker
**What goes wrong:** Worker's `ClaudeIntegration` uses session auto-resume based on user+directory. For task execution, each task should be independent — resuming a previous task's session could cause unexpected behavior.
**Why it happens:** `run_command()` defaults to auto-resuming existing sessions for the same user+directory.
**How to avoid:** Always pass `force_new=True` and `user_id=0` (or a worker-specific user ID) for task execution. Don't rely on session auto-resume for worker tasks.
**Warning signs:** Worker output includes stale context from previous tasks.

### Pitfall 6: Worker Task Execution Without Timeout
**What goes wrong:** Worker runs `ClaudeIntegration.run_command()` which has no built-in timeout. If Claude hangs, the worker blocks indefinitely and never reports result.
**Why it happens:** `run_command()` is async but has no timeout parameter. The `TaskTimeoutManager` in Phase 01 handles timeouts at the dispatch level, not the execution level.
**How to avoid:** Wrap `run_command()` in `asyncio.wait_for()` with the worker's timeout from `AgentProfile.timeout_seconds`. Alternatively, use the existing `TaskTimeoutManager` pattern — start timeout before execution, cancel after completion.
**Warning signs:** Worker appears "running" but never completes — Claude CLI is stuck.

## Code Examples

Verified patterns from official sources:

### Sending Task Message to Worker (from Boss)
```python
# Source: src/boss/task_dispatcher.py lines 158-221
async def _send_task_message(self, task: QueuedTask, worker_id: str) -> bool:
    worker_bot = self._bot_manager.get_bot(worker_id)
    if worker_bot is None or worker_bot.app is None:
        return False

    worker_chat_id = task.metadata.get("worker_chat_id")
    if not worker_chat_id:
        return False

    task_message = {
        "task_id": task.task_id,
        "type": task.type,
        "description": task.description,
        "skill_required": task.skill_required,
        "priority": priority_names.get(int(task.priority), "normal"),
        "timeout_seconds": task.timeout_seconds,
        "callback_chat_id": self._boss_chat_id,
        "created_at": task.created_at.isoformat(),
    }
    message_text = json.dumps(task_message, ensure_ascii=False)

    await worker_bot.app.bot.send_message(
        chat_id=worker_chat_id,
        text=message_text,
    )
    return True
```

### Parsing Worker Result (from Boss)
```python
# Source: src/boss/task_result.py lines 39-95
def parse_task_result(message_text: str, worker_id: str) -> Optional[TaskResult]:
    message_text = message_text.strip()
    if message_text.startswith("{"):
        try:
            data = json.loads(message_text)
            if "task_id" in data and "success" in data:
                task_id = data["task_id"]
                success = data["success"]
                if not isinstance(task_id, str) or not task_id:
                    return None
                if not isinstance(success, bool):
                    return None
                output = data.get("output", "")
                if isinstance(output, str) and len(output) > MAX_OUTPUT_LENGTH:
                    suffix = "...[truncated]"
                    output = output[: MAX_OUTPUT_LENGTH - len(suffix)] + suffix
                return TaskResult(
                    task_id=task_id,
                    worker_id=worker_id,
                    success=success,
                    output=output,
                    error=data.get("error"),
                    metadata=data.get("metadata", {}),
                )
        except json.JSONDecodeError:
            pass
    return None
```

### Worker Task Execution Pattern
```python
# Source: src/claude/facade.py run_command() + TaskResult dataclass
async def execute_worker_task(
    task_data: dict,
    claude_integration: ClaudeIntegration,
    approved_directory: str,
    bot_id: str,
    event_bus: EventBus,
) -> None:
    """Execute a task received from Boss and report result."""
    task_id = task_data["task_id"]
    description = task_data["description"]
    callback_chat_id = task_data["callback_chat_id"]
    working_dir = Path(approved_directory)

    try:
        response = await claude_integration.run_command(
            prompt=description,
            working_directory=working_dir,
            user_id=0,  # System task
            session_id=None,
            force_new=True,
        )

        result = TaskResult(
            task_id=task_id,
            worker_id=bot_id,
            success=not response.is_error,
            output=response.content[:4096] if response.content else "",
            error="Execution error" if response.is_error else None,
        )

        # Report back to Boss
        await event_bus.publish(TaskCompletedEvent(
            task_id=result.task_id,
            worker_bot_id=result.worker_id,
            success=result.success,
            output=result.output,
            bot_id=bot_id,
        ))
    except Exception as e:
        await event_bus.publish(TaskFailedEvent(
            task_id=task_id,
            worker_bot_id=bot_id,
            error=str(e),
            bot_id=bot_id,
        ))
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Single bot, no workers | Multi-bot with BotManager | Phase 9 (multi-bot isolation) | Each bot has independent Claude integration, session, auth |
| In-memory queue only | PersistentQueue with SQLite + crash recovery | Phase 01b | Tasks survive restart, dispatched tasks reset to pending |
| Manual dispatch tracking | EventBus + TaskDispatchedEvent | Phase 01b | Structured, decoupled communication |
| No structured results | TaskResult dataclass + TaskCompletedEvent | Phase 01 + 01b | Consistent result format with validation |
| No timeout management | TaskTimeoutManager with asyncio.Task | Phase 01 | Hard timeouts on all dispatched tasks |

**Deprecated/outdated:**
- `TaskQueue` (in-memory only): Superseded by `PersistentQueue` for production use. Keep for testing.
- Hardcoded `worker_chat_id` in task metadata: Phase 2 should auto-populate via worker registration at startup.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `claude-agent-sdk` is available as a Poetry dependency | Standard Stack | Worker execution cannot proceed without it |
| A2 | Bot middleware's `is_bot` filter blocks task messages from Boss to worker | Pitfall 3 | Worker receives zero tasks — complete failure mode |
| A3 | Worker chat IDs (Boss-to-worker private chat) can be discovered at startup via `get_me()` + message exchange | Pitfall 1 | Task dispatch fails silently without known chat_id |
| A4 | A single shared EventBus across all bot instances works correctly in the same Python process | Pitfall 2 | Events are invisible between bots — dispatch/receive broken |

## Open Questions

1. **Should workers be `ClaudeCodeBot` subclasses or standalone processes?**
   - What we know: `BotManager` already creates per-bot `ClaudeCodeBot` instances with independent `ClaudeIntegration`. The architecture supports in-process workers.
   - What's unclear: Whether running 4 bots in one process causes issues with Claude CLI sessions (each bot starts its own CLI). Memory/CPU impact.
   - Recommendation: Start with in-process workers (simpler, uses existing BotManager). If resource issues arise, move to separate processes (out of scope for Phase 2).

2. **What is the exact `user_id` for worker task execution?**
   - What we know: `ClaudeIntegration.run_command()` requires `user_id: int`. Workers have no real Telegram user — tasks are system-generated.
   - What's unclear: Using `user_id=0` may conflict with real users or violate expectations in session management.
   - Recommendation: Use a sentinel value (e.g., `-1` or `0`) consistently. Document that worker tasks are not attributed to real users.

3. **How does the worker distinguish task messages from regular messages?**
   - What we know: Boss sends task messages as JSON strings. Worker needs to know which messages are tasks vs. noise.
   - What's unclear: Could a worker receive non-task messages (e.g., from Telegram user who found the worker bot)?
   - Recommendation: Worker only accepts messages that parse as valid JSON with `task_id` field. All other messages are silently ignored. Additionally, restrict `ALLOWED_USERS` for workers to only include the Boss bot's Telegram user ID.

4. **What happens to worker task messages if the Boss bot is temporarily down?**
   - What we know: PersistentQueue survives restart. EventBus is in-memory.
   - What's unclear: If Boss sends `sendMessage` but crashes before publishing `TaskDispatchedEvent`, the worker may execute the task but Boss has no record.
   - Recommendation: Worker should verify task exists in persistent queue before executing. Add a `TaskQueueRepository.get_task()` check.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python 3.10+ | All bots | To be verified | — | Cannot proceed |
| Telegram Bot API (polling) | All 4 bots | To be verified | — | Webhook mode (requires public URL) |
| Claude Code CLI | Worker execution | To be verified | — | Cannot execute tasks |
| SQLite (aiosqlite) | Persistent queue | Available | 0.21.0 | — |
| 4 Telegram bot tokens | multi-bot.yaml | Available (in config) | — | Cannot start missing bots |

**Note:** Python 3.10+ and Claude Code CLI availability should be verified on the target machine before execution.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest-asyncio with `asyncio_mode = "auto"` |
| Config file | `pyproject.toml` (pytest section) |
| Quick run command | `poetry run pytest tests/unit/test_<module>.py -x` |
| Full suite command | `make test` |

### Phase Requirements to Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-02 | Worker receives task, validates skill scope, executes in approved directory | unit | `poetry run pytest tests/unit/test_worker_handler.py -x` | Wave 0 |
| REQ-02 | Worker rejects task outside skill scope | unit | `poetry run pytest tests/unit/test_worker_validation.py -x` | Wave 0 |
| REQ-06 | Worker startup registers with EventBus and Boss | integration | `poetry run pytest tests/integration/test_worker_lifecycle.py -x` | Wave 0 |
| REQ-06 | Worker health check returns structured status | unit | `poetry run pytest tests/unit/test_worker_health.py -x` | Wave 0 |
| REQ-07 | Worker reports structured result on success | unit | `poetry run pytest tests/unit/test_worker_result.py -x` | Wave 0 |
| REQ-07 | Worker reports error on execution failure | unit | `poetry run pytest tests/unit/test_worker_error.py -x` | Wave 0 |

### Sampling Rate
- **Per task commit:** `poetry run pytest tests/unit/test_worker_*.py -x`
- **Per wave merge:** `make test`
- **Phase gate:** Full suite green before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `tests/unit/test_worker_handler.py` — covers REQ-02 task reception and execution
- [ ] `tests/unit/test_worker_validation.py` — covers REQ-02 skill scope validation
- [ ] `tests/integration/test_worker_lifecycle.py` — covers REQ-06 lifecycle
- [ ] `tests/unit/test_worker_health.py` — covers REQ-06 health check
- [ ] `tests/unit/test_worker_result.py` — covers REQ-07 structured results
- [ ] `tests/unit/test_worker_error.py` — covers REQ-07 error reporting
- [ ] `tests/conftest.py` — shared fixtures for worker tests (mock ClaudeIntegration, mock EventBus)

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | yes | Worker bots use `ALLOWED_USERS` restricted to Boss bot's Telegram ID |
| V4 Access Control | yes | `AgentProfile.can_receive_from` — worker only accepts from Boss (defense in depth D-14) |
| V5 Input Validation | yes | `parse_task_result()` validates JSON schema; `SecurityValidator` still applies to worker execution |
| V6 Cryptography | no | No custom cryptography — Telegram API handles TLS |

### Known Threat Patterns for Worker Protocol

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Task message spoofing (fake task sent to worker) | Spoofing | Middleware `is_bot` filter + JSON schema validation + `TaskQueueRepository.get_task()` verification before execution |
| Result spoofing (fake result sent to Boss) | Spoofing | `TaskDispatcher.handle_result()` validates `task_id` in `_active_tasks` (anti-spoofing T-01-07) |
| Directory escape via worker execution | Tampering | Per-worker `approved_directory` enforcement in `ClaudeIntegration.run_command()` |
| Denial of service (flood worker with tasks) | Denial of Service | `TaskQueue` bounded size (100), `max_concurrent_tasks` per worker profile, rate limiter on Boss dispatch (1 req/sec) |

## Sources

### Primary (HIGH confidence)
- [VERIFIED: codebase] `src/boss/task_dispatcher.py` — Task dispatch logic with JSON message sending
- [VERIFIED: codebase] `src/boss/persistent_queue.py` — PersistentQueue with SQLite crash recovery
- [VERIFIED: codebase] `src/boss/task_queue.py` — QueuedTask, TaskPriority, in-memory queue
- [VERIFIED: codebase] `src/events/bus.py` — EventBus pub/sub implementation
- [VERIFIED: codebase] `src/events/types.py` — TaskDispatchedEvent, TaskCompletedEvent, TaskFailedEvent
- [VERIFIED: codebase] `src/boss/task_result.py` — TaskResult dataclass and parse_task_result()
- [VERIFIED: codebase] `src/bot/manager.py` — BotManager multi-bot lifecycle
- [VERIFIED: codebase] `src/bot/core.py` — ClaudeCodeBot with middleware and handler registration
- [VERIFIED: codebase] `src/claude/facade.py` — ClaudeIntegration.run_command() interface
- [VERIFIED: codebase] `src/config/agent_profile.py` — AgentRegistry, AgentProfile, skill matching
- [VERIFIED: codebase] `src/config/multi_bot.py` — BotConfig, MultiBotConfig YAML loading
- [VERIFIED: codebase] `src/storage/repositories.py` — TaskQueueRepository (14 methods)
- [VERIFIED: codebase] `src/storage/models.py` — TaskQueueItemModel with result/metadata fields
- [VERIFIED: codebase] `config/agent-profiles.yaml` — Worker definitions (coder, researcher, qa)
- [VERIFIED: codebase] `config/multi-bot.yaml` — Bot tokens and approved directories

### Secondary (MEDIUM confidence)
- [VERIFIED: runtime] python-telegram-bot 22.6 confirmed via import
- [VERIFIED: runtime] aiosqlite 0.21.0 confirmed via import
- [CITED: python-telegram-bot docs] `AIORateLimiter` built into Application.builder (used in core.py)

### Tertiary (LOW confidence)
- [ASSUMED] Claude Code CLI must be installed on the target machine for worker execution — not verified on this system
- [ASSUMED] All 4 bot tokens in multi-bot.yaml are valid and active — not verified via Telegram API

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — all libraries verified via runtime import or codebase analysis
- Architecture: MEDIUM — patterns derived from existing codebase, but worker-specific handlers not yet implemented
- Pitfalls: MEDIUM — identified through code analysis; some need runtime validation (especially Pitfall 3 middleware filter)

**Research date:** 2026-04-13
**Valid until:** 2026-05-13 (30 days — stable codebase, no fast-moving dependencies expected)
