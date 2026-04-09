# Architecture

**Analysis Date:** 2026-04-09

## Pattern Overview

**Overall:** Async event-driven bot with layered middleware and dependency injection via `context.bot_data`. Two operating modes (agentic default, classic) share the same middleware chain but route through different handler sets.

**Key Characteristics:**
- Single-process async architecture (asyncio event loop shared between Telegram bot, FastAPI server, APScheduler, and EventBus)
- Three-layer middleware pipeline (security → auth → rate limit) registered as handler groups with negative group numbers
- Dependency injection through `context.bot_data` dict — handlers access `context.bot_data["claude_integration"]`, `context.bot_data["storage"]`, etc.
- Session auto-resume: Claude session IDs come from `ResultMessage.session_id` (Claude's side), persisted in SQLite, looked up per user+directory
- Pub/sub event bus decouples external triggers (webhooks, cron jobs) from Claude execution
- Custom `StopAwareUpdateProcessor` allows `stop:` callbacks to bypass the sequential lock and interrupt running Claude commands

## Layers

**Entry Layer (Telegram + API):**
- Purpose: Receive user input and external events
- Location: `src/bot/core.py` (Telegram), `src/api/server.py` (FastAPI)
- Contains: `ClaudeCodeBot`, `StopAwareUpdateProcessor`, FastAPI webhook endpoints
- Depends on: python-telegram-bot, FastAPI/uvicorn
- Used by: Middleware and handlers

**Middleware Layer:**
- Purpose: Cross-cutting concerns (security, auth, rate limiting)
- Location: `src/bot/middleware/auth.py`, `src/bot/middleware/security.py`, `src/bot/middleware/rate_limit.py`
- Contains: `auth_middleware`, `security_middleware`, `rate_limit_middleware`
- Depends on: `AuthenticationManager`, `SecurityValidator`, `RateLimiter`
- Used by: All incoming Telegram updates (group -3, -2, -1)

**Orchestration Layer:**
- Purpose: Route messages to correct handlers based on mode
- Location: `src/bot/orchestrator.py`
- Contains: `MessageOrchestrator` — wraps handlers with `_inject_deps()`, manages agentic/classic routing, project-thread routing
- Depends on: All handler modules, `MessageOrchestrator._inject_deps()` wraps every handler
- Used by: `ClaudeCodeBot._register_handlers()`

**Handler Layer:**
- Purpose: Process commands and messages
- Location: `src/bot/handlers/command.py` (13 classic commands), `src/bot/handlers/message.py`, `src/bot/handlers/callback.py`
- Contains: Command handlers (`start_command`, `new_session`, `change_directory`, etc.), message handler, callback handler
- Depends on: `ClaudeIntegration`, `SecurityValidator`, `AuditLogger` from `context.bot_data`
- Used by: `MessageOrchestrator._register_classic_handlers()` or `_register_agentic_handlers()`

**Claude Integration Layer:**
- Purpose: Communicate with Claude Code
- Location: `src/claude/facade.py`, `src/claude/sdk_integration.py`, `src/claude/session.py`, `src/claude/monitor.py`
- Contains: `ClaudeIntegration` (facade), `ClaudeSDKManager` (SDK wrapper), `SessionManager`, `ToolMonitor`
- Depends on: `claude-agent-sdk` (`ClaudeSDKClient`), `aiosqlite`
- Used by: All handlers that invoke Claude

**Event Bus Layer:**
- Purpose: Decouple external triggers from Claude execution
- Location: `src/events/bus.py`, `src/events/types.py`, `src/events/handlers.py`, `src/events/middleware.py`
- Contains: `EventBus` (async pub/sub), `AgentHandler`, `EventSecurityMiddleware`
- Depends on: `ClaudeIntegration`, `SecurityValidator`
- Used by: Webhook server (`src/api/server.py`), scheduler (`src/scheduler/scheduler.py`)

**Storage Layer:**
- Purpose: Persistence via SQLite with repository pattern
- Location: `src/storage/database.py`, `src/storage/facade.py`, `src/storage/repositories.py`, `src/storage/models.py`, `src/storage/session_storage.py`
- Contains: `DatabaseManager` (connection pool), `Storage` (unified facade), 8 repositories
- Depends on: `aiosqlite`
- Used by: All layers

**Security Layer:**
- Purpose: Auth, input validation, rate limiting, audit logging
- Location: `src/security/auth.py`, `src/security/validators.py`, `src/security/rate_limiter.py`, `src/security/audit.py`
- Contains: `AuthenticationManager`, `SecurityValidator`, `RateLimiter`, `AuditLogger`
- Depends on: Configuration from `Settings`
- Used by: Middleware, Claude SDK manager (tool validation), event middleware

## Data Flow

### Agentic Mode (default): Message → Claude → Response

```
1. Telegram message arrives
2. StopAwareUpdateProcessor routes to PTB
3. Middleware chain (groups -3, -2, -1):
   a. security_middleware — validates inputs (skipped in agentic mode for text)
   b. auth_middleware — whitelist check, auto-authenticates known users
   c. rate_limit_middleware — token bucket + cost check
4. MessageOrchestrator._inject_deps() wraps handler, injects context.bot_data
5. If ENABLE_PROJECT_THREADS=true, _apply_thread_routing_context() enforces strict topic routing
6. MessageOrchestrator.agentic_text() receives the message
7. DraftStreamer shows typing indicator (refreshes every ~2s)
8. ClaudeIntegration.run_command() called with:
   - prompt = user message text
   - working_directory = from context.user_data or APPROVED_DIRECTORY
   - session_id = auto-resumed from SQLite (user + directory match)
   - on_stream = callback for real-time progress updates
9. ClaudeSDKManager.execute_command():
   - Builds ClaudeAgentOptions (allowed_tools, sandbox, system_prompt with CLAUDE.md)
   - Creates ClaudeSDKClient, calls client.query(prompt)
   - Streams messages via client._query.receive_messages()
   - Handles interrupt via asyncio.Event racing
   - Retries on transient CLIConnectionError (exponential backoff)
10. Response parsed: content, cost, tools_used, session_id from ResultMessage
11. SessionManager.update_session() assigns real session_id and persists
12. Storage.save_claude_interaction() saves message, tool usage, cost, audit
13. ResponseFormatter formats output (HTML, splits at 4096 chars)
14. Verbose progress messages sent during execution (level 0/1/2)
15. Final response sent back to Telegram user
```

### External Triggers (Webhook/Scheduler) → Claude → Notification

```
1. POST /webhooks/{provider} → FastAPI endpoint
2. Signature verification (GitHub HMAC-SHA256 or Bearer token)
3. Atomic deduplication: INSERT OR IGNORE into webhook_events table
4. EventBus.publish(WebhookEvent)
5. AgentHandler.handle_webhook() → ClaudeIntegration.run_command()
6. ClaudeIntegration returns response
7. EventBus.publish(AgentResponseEvent)
8. NotificationService delivers to configured NOTIFICATION_CHAT_IDS

SCHEDULER PATH:
1. APScheduler fires cron job → JobScheduler._fire_event()
2. EventBus.publish(ScheduledEvent)
3. AgentHandler.handle_scheduled() → ClaudeIntegration.run_command()
4. Response published as AgentResponseEvent
5. NotificationService delivers (rate-limited, 1.1s per chat)
```

### Stop/Interrupt Flow

```
1. User taps stop button → callback query with data "stop:<request_id>"
2. StopAwareUpdateProcessor detects priority prefix → bypasses sequential lock
3. _handle_stop_callback() sets ActiveRequest.interrupt_event
4. SDK manager's interrupt watcher detects the event → cancels run_task
5. ClaudeSDKClient.interrupt() called
6. run_command() returns with interrupted=True
7. Handler sends "Stopped" confirmation
```

## Key Abstractions

**MessageOrchestrator** (`src/bot/orchestrator.py`):
- Purpose: Single entry point for all Telegram updates, mode-aware routing
- Pattern: Handler registration + dependency injection wrapper
- Key methods: `register_handlers()`, `_inject_deps()`, `agentic_text()`, `agentic_start()`
- Manages `_active_requests` dict for interrupt support

**ClaudeIntegration** (`src/claude/facade.py`):
- Purpose: Facade over ClaudeSDKManager + SessionManager
- Pattern: Facade — hides SDK complexity, handles session auto-resume, retry on resume failure
- Key method: `run_command()` — session lookup → execute → update → persist

**EventBus** (`src/events/bus.py`):
- Purpose: Async pub/sub for typed events
- Pattern: Queue-based dispatch — events queued, dispatched concurrently to all matching handlers
- Event types: `UserMessageEvent`, `WebhookEvent`, `ScheduledEvent`, `AgentResponseEvent`

**Storage** (`src/storage/facade.py`):
- Purpose: Unified interface over 8 repositories
- Pattern: Facade + Repository
- Key method: `save_claude_interaction()` — atomic save of message, tool usage, cost, audit in one call

**SecurityValidator** (`src/security/validators.py`):
- Purpose: Path traversal prevention, command injection detection, file upload validation
- Pattern: Stateless validator with configurable approved directory
- Can be relaxed with `DISABLE_SECURITY_PATTERNS=true`

## Entry Points

**`src/main.py:run()`**:
- Triggers: CLI invocation (`claude-telegram-bot`)
- Responsibilities: Parse args, setup logging, load config, create all components, start async event loop
- Creates: Bot, ClaudeIntegration, Storage, EventBus, AuthManager, RateLimiter, SecurityValidator

**`src/main.py:create_application()`**:
- Triggers: Called by `main()`
- Responsibilities: Wire up all components, inject dependencies into dict, return app dict

**`src/main.py:run_application()`**:
- Triggers: Called after create_application()
- Responsibilities: Initialize bot, start event bus, optionally start API server + scheduler, handle shutdown signals
- Creates: NotificationService, JobScheduler (conditional), FastAPI server (conditional), ProjectThreadManager (conditional)

## Error Handling

**Strategy:** Structured logging with structlog, exception classes in `src/exceptions.py`, user-friendly error messages mapped by type in `ClaudeCodeBot._error_handler()`.

**Patterns:**
- `ApplicationHandlerStop` raised by middleware to block processing chain
- Retry with exponential backoff in `ClaudeSDKManager.execute_command()` (transient `CLIConnectionError` only; `TimeoutError` never retried)
- Session resume fallback: if resume fails, clean stale session and retry as fresh
- Interrupt via `asyncio.Event` racing against the SDK client task
- Event handlers use `asyncio.gather(..., return_exceptions=True)` for error isolation

## Cross-Cutting Concerns

**Logging:** structlog throughout — JSON in production, console renderer in debug mode. All loggers via `structlog.get_logger()`.

**Validation:** Two layers — middleware-level (`SecurityValidator` for classic mode, skipped in agentic mode) and SDK-level (`can_use_tool` callback for tool permission validation). `DISABLE_TOOL_VALIDATION=true` bypasses SDK-level checks.

**Authentication:** Whitelist-based (`ALLOWED_USERS`) with optional token auth. Auto-authenticates on first message. Session management via `InMemoryTokenStorage` (noted TODO for DB storage).

**Concurrency:** Sequential update processing via `StopAwareUpdateProcessor` (one message at a time), with priority bypass for `stop:` callbacks. Event bus dispatches handlers concurrently.

## Known Limitations

1. **Audit logging is in-memory** — `InMemoryAuditStorage` loses data on restart. `src/main.py` line ~90 has a `TODO: Use database storage in production`.
2. **Token auth storage is in-memory** — `InMemoryTokenStorage` loses tokens on restart. `src/main.py` line ~87 has a `TODO: Use database storage`.
3. **No Sentry integration wired** — `sentry_dsn` setting exists but is never consumed.
4. **Rate limiter is in-memory** — `RateLimiter` uses dicts, resets on restart. Cost tracking resets every 24h in-memory.
5. **No admin role** — `admin_required()` middleware in `src/bot/middleware/auth.py` is a placeholder with no real admin check.
6. **No test for agentic mode streaming** — The orchestrator's `agentic_text()` handler (1762 lines) is the most complex file but has limited test coverage for the streaming path.
7. **SQLite WAL mode only enabled in migration 3** — Older databases may not have WAL.

---

*Architecture analysis: 2026-04-09*
