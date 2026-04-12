# Phase 9: Storage Multi-Tenancy - Context

**Gathered:** 2026-04-10
**Status:** Ready for planning

<domain>
## Phase Boundary

Thêm `bot_id` isolation vào SQLite — sessions, users, messages, audit logs, cost tracking phân biệt theo bot. Migration an toàn, backward compatible với single-bot mode (`bot_id = "default"`). Chỉ data layer, không thay đổi runtime.

</domain>

<decisions>
## Implementation Decisions

### Migration Strategy
- **D-01:** Migration #5 duy nhất — `ALTER TABLE ADD COLUMN bot_id TEXT NOT NULL DEFAULT 'default'` cho 6 bảng: `users`, `sessions`, `messages`, `tool_usage`, `audit_log`, `cost_tracking`
- **D-02:** Dữ liệu cũ tự động gán `'default'` — không cần backfill script riêng
- **D-03:** Composite indexes thay thế index cũ: `(bot_id, user_id)`, `(bot_id, session_id)`, `(bot_id, user_id, date)` — query nhanh khi lọc theo bot
- **D-04:** Drop old indexes trước khi tạo mới (`DROP INDEX IF EXISTS` → `CREATE INDEX`)

### Query Scoping
- **D-05:** `bot_id` là optional param với `default="default"` trên mọi repository method — KHÔNG auto-inject từ context
- **D-06:** Repository giữ pure — nhận param trực tiếp, không dependency injection magic, dễ test
- **D-07:** WHERE clause luôn có `AND bot_id = ?` — đảm bảo isolation ở mọi query

### Session Isolation
- **D-08:** Session scoped theo `(bot_id, user_id, project_path)` — cùng user, cùng project, khác bot → session khác nhau
- **D-09:** User record cũng phân biệt theo bot_id — cùng telegram user ID qua 2 bot → 2 records riêng (cost tracking, message count độc lập)
- **D-10:** Session ID từ Claude SDK có thể trùng giữa bots — luôn filter theo `bot_id` khi lookup

### Cost Tracking
- **D-11:** Cost tracking per-bot + per-user — `CostTrackingModel` thêm field `bot_id`
- **D-12:** Budget limit (`claude_max_cost_per_user`) vẫn apply per-user — không thay đổi behavior
- **D-13:** Query linh hoạt: `SUM WHERE bot_id = 'bot_1'` (per-bot) hoặc `SUM WHERE user_id = 123` (tất cả bots)

### Backward Compatibility
- **D-14:** KHÔNG tạo wrapper layer — default param `'default'` đủ để single-bot code không đổi
- **D-15:** Multi-bot caller (BotManager, Phase 10) tự truyền `bot_id` khi gọi repository
- **D-16:** Single-bot code gọi `repo.get_user(123)` → vẫn hoạt động, không cần sửa calling code

### Claude's Discretion
- Thứ tự column trong composite indexes (performance tuning)
- Có thêm UNIQUE constraints `(bot_id, ...)` hay không
- Format error message khi bot_id mismatch

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Storage layer
- `src/storage/database.py` — Migration system (migration 5 thêm vào list), pool management
- `src/storage/models.py` — Data models (tất cả cần thêm bot_id field)
- `src/storage/repositories.py` — Repository pattern (tất cả queries cần bot_id filter)
- `src/storage/facade.py` — StorageFacade, nơi tạo repository instances

### Upstream dependencies
- `src/config/multi_bot.py` — BotConfig.id là nguồn bot_id cho multi-bot mode
- `src/config/loader.py` — `create_bot_settings()` factory
- `.planning/phases/08-multi-bot-config-layer/08-CONTEXT.md` — Phase 8 decisions
- `.planning/ROADMAP.md` — Phase 9 success criteria, 3 plans
- `.planning/PROJECT.md` — Key Decisions section (SQLite multi-tenant đã quyết định)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `DatabaseManager._run_migrations()` — migration runner hiện tại, chỉ thêm migration 5 vào list
- `DatabaseManager._get_schema_version()` / `_set_schema_version()` — version tracking có sẵn
- `UserRepository`, `SessionRepository`, `MessageRepository`, `ToolUsageRepository`, `AuditLogRepository` — 5 repo cần update
- `CostTrackingRepository` — cần thêm bot_id

### Established Patterns
- Repository constructor nhận `DatabaseManager` — pattern giữ nguyên
- Models dùng dataclass + `from_row()` — thêm bot_id field với default
- `aiosqlite` với `detect_types=sqlite3.PARSE_DECLTYPES` — datetime conversion hoạt động tốt
- Migrations dùng `executescript()` — migration 5 cùng pattern

### Integration Points
- `src/storage/facade.py` — StorageFacade tạo repositories, multi-bot sẽ tạo nhiều instances với bot_id khác nhau
- `src/main.py:create_application()` — khởi tạo storage
- `src/bot/orchestrator.py` — handlers access repos qua `context.bot_data["storage"]`
- Session ID từ Claude SDK `ResultMessage` — không generate locally, collision giữa bots có thể xảy ra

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
