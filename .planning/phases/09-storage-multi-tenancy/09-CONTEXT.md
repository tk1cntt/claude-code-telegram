# Phase 9: Storage Multi-Tenancy - Context

**Gathered:** 2026-04-10
**Status:** Ready for planning

<domain>
## Phase Boundary

Thêm `bot_id` isolation vào SQLite — sessions, users, messages, audit logs, cost tracking phân biệt theo bot. Migration an toàn, backward compatible với single-bot mode (bot_id = "default"). Không thay đổi runtime — chỉ data layer.

</domain>

<decisions>
## Implementation Decisions

### Migration Strategy
- **D-01:** 1 migration script duy nhất (migration #5) — `ALTER TABLE` cho 6 bảng: `users`, `sessions`, `messages`, `tool_usage`, `audit_log`, `cost_tracking`
- **D-02:** `bot_id TEXT NOT NULL DEFAULT 'default'` — dữ liệu cũ tự động gán `'default'`, không cần backfill script riêng
- **D-03:** Composite indexes thay vì index riêng — `(bot_id, user_id)`, `(bot_id, session_id)`, `(bot_id, user_id, date)` — query nhanh khi lọc theo bot
- **D-04:** Drop old indexes trước khi tạo mới — `DROP INDEX IF EXISTS` rồi `CREATE INDEX` — tránh conflict

### Query Scoping
- **D-05:** `bot_id` là optional param với default `'default'` trên mọi repository method — KHÔNG auto-inject từ context
- **D-06:** Repository giữ pure — nhận param, không dependency injection magic, dễ test
- **D-07:** WHERE clause luôn có `AND bot_id = ?` — đảm bảo isolation ở mọi query

### Session Isolation
- **D-08:** Session scoped theo `(bot_id, user_id, project_path)` — cùng user, cùng project, khác bot → session khác nhau
- **D-09:** User model cũng thêm `bot_id` — cùng telegram user ID qua 2 bot → 2 user records riêng (cost tracking, message count phân biệt)
- **D-10:** Session ID từ Claude SDK có thể trùng giữa bots — luôn filter theo `bot_id` khi lookup

### Cost Tracking
- **D-11:** Cost tracking per-bot + per-user — `CostTrackingModel` thêm field `bot_id`
- **D-12:** Budget limit (`claude_max_cost_per_user`) vẫn apply per-user — không thay đổi behavior hiện tại
- **D-13:** Query aggregation linh hoạt — `SUM WHERE bot_id = 'bot_1'` hoặc `SUM WHERE user_id = 123` (tất cả bots)

### Backward Compatibility
- **D-14:** KHÔNG tạo wrapper layer — default param `'default'` đủ để single-bot mode hoạt động không đổi
- **D-15:** Multi-bot caller (BotManager, Phase 10) tự quản lý `bot_id` khi gọi repository
- **D-16:** Single-bot code gọi `repo.get_user(123)` → vẫn hoạt động, không cần sửa calling code

### Claude's Discretion
- Exact composite index column order (performance tuning)
- Whether to add UNIQUE constraints on `(bot_id, ...)` combinations
- Error message format when bot_id mismatch detected

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Storage layer
- `src/storage/database.py` — Migration system (migration 5 goes here), pool management
- `src/storage/models.py` — Data models (all need bot_id field added)
- `src/storage/repositories.py` — Repository pattern (all queries need bot_id filter)

### Upstream dependencies
- `.planning/phases/08-multi-bot-config-layer/08-CONTEXT.md` — BotConfig model, bot_id source
- `.planning/ROADMAP.md` — Phase 9 success criteria, plan breakdown
- `.planning/PROJECT.md` — Key Decisions: "SQLite multi-tenant (bot_id columns)"

### Config layer
- `src/config/multi_bot.py` — BotConfig.id là nguồn bot_id cho multi-bot mode
- `src/config/loader.py` — `create_bot_settings()` factory, settings per-bot

No external specs — requirements fully captured in decisions above.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `DatabaseManager._run_migrations()` — migration runner hiện tại, chỉ cần thêm migration 5 vào list
- `DatabaseManager._get_schema_version()` / `_set_schema_version()` — version tracking đã có sẵn
- `UserRepository`, `SessionRepository`, `MessageRepository`, `ToolUsageRepository`, `AuditLogRepository` — 5 repo cần update
- `CostTrackingRepository` — cần thêm bot_id vào model + queries

### Established Patterns
- Repository constructor nhận `DatabaseManager` — pattern giữ nguyên, chỉ thêm bot_id param vào methods
- Models dùng dataclass + `from_row()` — thêm bot_id field với default
- `aiosqlite` với `detect_types=sqlite3.PARSE_DECLTYPES` — datetime conversion đã hoạt động
- All migrations use `executescript()` — migration 5 cũng dùng pattern này

### Integration Points
- `src/storage/facade.py` — StorageFacade tạo repositories, sẽ cần pass bot_id khi tạo
- `src/main.py:create_application()` — khởi tạo storage, multi-bot sẽ tạo nhiều StorageFacade instances
- `src/bot/orchestrator.py` — handlers access repos qua `context.bot_data["storage"]` — multi-bot mode cần per-bot storage
- Session ID comes from Claude SDK `ResultMessage` — not generated locally, so collision between bots is possible

</code_context>

<specifics>
## Specific Ideas

- "Mỗi bot có thể có approved_directory khác nhau → session path collision là thật"
- "Cùng telegram user ID qua 2 bot → 2 user records riêng"
- "Budget limit vẫn global per-user — cost tracking phân biệt per-bot để biết cost mỗi bên"

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within phase scope.

</deferred>

---

*Phase: 09-storage-multi-tenancy*
*Context gathered: 2026-04-10*
