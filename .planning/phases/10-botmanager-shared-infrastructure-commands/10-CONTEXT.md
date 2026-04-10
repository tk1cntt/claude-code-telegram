# Phase 10: BotManager + Shared Infrastructure + Commands - Context

**Gathered:** 2026-04-10 (assumptions mode)
**Status:** Ready for planning

<domain>
## Phase Boundary

Runtime orchestration — BotManager factory quản lý N bot instances trong cùng event loop, shared infrastructure routing với bot_id, bot management commands (/list_bots, /status), integration tests. Backward compatible với single-bot mode. Phụ thuộc vào Phase 8 (config layer) và Phase 9 (storage multi-tenancy).

</domain>

<decisions>
## Implementation Decisions

### BotManager Architecture
- **D-01:** BotManager **replace** pattern `create_application()` trong `main.py` — trở thành factory mới, tạo N `ClaudeCodeBot` instances, quản lý lifecycle trong cùng event loop
- **D-02:** `ClaudeCodeBot` class (`src/bot/core.py`) giữ nguyên — BotManager chỉ tạo và quản lý N instances
- **D-03:** `main.py` refactor: thay vì gọi `create_application() + run_application()`, gọi `BotManager.create() + BotManager.run()`

### Shared vs Per-Bot Services
- **D-04:** Shared (singleton): EventBus (thêm bot_id routing), SecurityValidator (stateless), Storage (đã multi-tenant từ Phase 9)
- **D-05:** Per-bot (factory): ClaudeIntegration (khác sessions/API keys/working dirs), AuthManager (khác whitelist), RateLimiter (keyed `bot_id+user_id`), NotificationService (khác bot instance), FeatureRegistry, SessionManager, MessageOrchestrator
- **D-06:** ClaudeIntegration factory — shared factory pattern, tạo instance per-bot khi BotManager init
- **D-07:** Audit log ghi `bot_id` cho mọi actions (đã có sẵn trong schema từ Phase 9)

### Startup/Shutdown Error Handling
- **D-08:** Retry failed bot 3 lần với exponential backoff (1s, 2s, 4s) trước khi mark "error"
- **D-09:** Partial start — các bot không lỗi vẫn khởi động bình thường, bot lỗi marked "error" trong health status
- **D-10:** Ordered shutdown: scheduler.stop() → notification_service.stop() → event_bus.stop() → all bots stop() → claude_integration.shutdown() → storage.close()
- **D-11:** 1 bot fail KHÔNG crash các bot khác — logged và reported qua health check

### Management Commands
- **D-12:** `/list_bots` và `/status` hoạt động trên **bất kỳ bot nào** — mỗi bot có reference tới BotManager registry, tất cả trả lời giống nhau (danh sách tất cả bots với status: running/stopped/error)
- **D-13:** Commands registered per-bot trong `_register_agentic_handlers()` — mỗi bot instance tự register commands của mình
- **D-14:** `/status` hiển thị per-bot status (running/stopped/error) trong danh sách

### BotManager State
- **D-15:** BotManager duy trì health registry — dict của `{bot_id: BotHealth}` với status: running/stopped/error, last_heartbeat, error_message
- **D-16:** Health check endpoint — Telegram-only (qua `/list_bots` command), không cần REST endpoint riêng ở phase này

### Claude's Discretion
- Exact implementation của BotManager.create() — class structure, method signatures
- Health check response format (text style cho /list_bots)
- Integration test infrastructure approach (mock vs real)
- Retry backoff implementation details (asyncio.sleep vs scheduler)

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### BotManager architecture
- `src/main.py` — Current create_application() + run_application() pattern, needs refactoring
- `src/bot/core.py` — ClaudeCodeBot class (initialization, lifecycle, middleware wiring)
- `src/bot/orchestrator.py` — MessageOrchestrator (handler registration, dependency injection)
- `.planning/ROADMAP.md` — Phase 10 detail, 5 plans, success criteria
- `.planning/phases/08-multi-bot-config-layer/08-CONTEXT.md` — Phase 8 decisions (config factory)
- `.planning/phases/09-storage-multi-tenancy/09-CONTEXT.md` — Phase 9 decisions (storage multi-tenancy)

### Shared infrastructure
- `src/events/bus.py` — EventBus (pub/sub, needs bot_id routing)
- `src/security/validators.py` — SecurityValidator (stateless, shared)
- `src/storage/facade.py` — Storage (multi-tenant ready, bot_id params)
- `src/notifications/service.py` — NotificationService (per-bot, needs bot instance)

### Config layer
- `src/config/loader.py` — `load_all_bot_configs()` factory, `create_bot_settings()`
- `src/config/multi_bot.py` — BotConfig, MultiBotConfig models

### Per-bot components
- `src/claude/facade.py` — ClaudeIntegration (per-bot factory pattern)
- `src/claude/session.py` — SessionManager (per-bot, keyed by bot_id+user_id)
- `src/security/rate_limiter.py` — RateLimiter (needs bot_id+user_id keying)
- `src/bot/features/registry.py` — FeatureRegistry (per-bot initialization)

No external specs — requirements fully captured in decisions above.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `ClaudeCodeBot` (src/bot/core.py): Already encapsulated per-bot lifecycle — start(), stop(), initialize(), _add_middleware(), register_handlers()
- `StopAwareUpdateProcessor` (src/bot/update_processor.py): PTB concurrency control, reusable per-bot
- `MessageOrchestrator._inject_deps()`: Pattern for per-bot dependency injection via context.bot_data
- `EventBus`: Central pub/sub — needs bot_id field on events and routing in dispatch
- `DatabaseManager`: Shared storage with multi-tenant repos (bot_id params from Phase 9)
- `load_all_bot_configs()`: Returns (global_settings, list[Settings]) — ready to iterate for BotManager

### Established Patterns
- `create_application()` creates ALL deps in one flat dict — BotManager needs per-bot dep dicts
- Middleware wrapped by `_create_middleware_handler()` injecting `self.deps` into `context.bot_data`
- FeatureRegistry conditional init via feature flags — pattern per-bot
- Signal handlers (SIGINT/SIGTERM) set single asyncio.Event — still valid for BotManager shutdown
- `asyncio.wait(..., return_when=FIRST_COMPLETED)` for concurrent task management

### Integration Points
- `main.py:run_application()` — currently manages single bot tasks, needs N-bot task management
- `main.py` finally block — ordered shutdown of 7 components, needs BotManager loop
- `ClaudeCodeBot.initialize()` — creates Application + registers handlers + adds middleware
- `handlers` access deps via `context.bot_data["storage"]` etc. — pattern unchanged, per-bot dicts
- Event types (UserMessageEvent, WebhookEvent, ScheduledEvent, AgentResponseEvent) — need bot_id field

</code_context>

<specifics>
## Specific Ideas

- BotManager health registry: `{bot_id: BotHealth(status, last_heartbeat, error_message)}`
- `/list_bots` output format: table-style listing all bots with status indicators
- "1 bot fail không crash các bot khác" — từ ROADMAP plan 10-02
- "Startup/shutdown tuần tự — init tất cả → start tất cả → stop có thứ tự" — từ ROADMAP success criteria

</specifics>

<deferred>
## Deferred Ideas

None — analysis stayed within phase scope.

</deferred>

---

*Phase: 10-botmanager-shared-infrastructure-commands*
*Context gathered: 2026-04-10*
