# Multi-Bot Requirements

**Defined:** 2026-04-10
**Core Value:** Vận hành nhiều Telegram bot từ một codebase duy nhất — mỗi bot độc lập về config, session, users, nhưng shared infrastructure (storage, Claude integration, event bus).

---

## Phase 8: Config Layer

### CONFIG — Multi-Bot Configuration

- [ ] **CONF-01**: YAML config file định nghĩa danh sách bots (token, username, approved_directory)
- [ ] **CONF-02**: Settings loader đọc được multi-bot config từ YAML
- [ ] **CONF-03**: Mỗi bot có Settings instance riêng biệt, không dùng global singleton
- [ ] **CONF-04**: Backward compatible — mode 1 bot vẫn hoạt động bình thường (single-token `.env`)

---

## Phase 9: Storage Multi-Tenancy

### STORAGE — Multi-Tenant Data Isolation

- [ ] **STOR-01**: Thêm `bot_id` column vào bảng: `users`, `sessions`, `messages`, `audit_log`, `tool_usage`
- [ ] **STOR-02**: Migration script SQLite ALTER TABLE an toàn (idempotent)
- [ ] **STOR-03**: Repository pattern update — tất cả queries filter theo `bot_id`
- [ ] **STOR-04**: Session isolation — user trên bot A không nhìn thấy session trên bot B
- [ ] **STOR-05**: Cost tracking phân biệt theo bot (per-bot + per-user)

### BACKWARD (Storage)

- [ ] **BACK-02**: Không thay đổi interface của ClaudeIntegration.run_command()
- [ ] **BACK-03**: Không thay đổi Telegram handler signatures
- [ ] **BACK-04**: Migration script không phá dữ liệu hiện tại

---

## Phase 10: BotManager + Integration

### FACTORY — Bot Instance Lifecycle

- [ ] **FAC-01**: BotManager class quản lý creation/start/stop của nhiều ClaudeCodeBot instances
- [ ] **FAC-02**: Mỗi bot instance có Application, MessageOrchestrator, SessionManager riêng
- [ ] **FAC-03**: Tất cả bot instances chạy trong cùng asyncio event loop
- [ ] **FAC-04**: Startup/shutdown tuần tự — init tất cả → start tất cả → stop có thứ tự
- [ ] **FAC-05**: Health check endpoint cho mỗi bot (running/stopped/error)

### SHARED — Shared Infrastructure

- [ ] **SHARED-01**: EventBus shared global — events có `bot_id` để routing
- [ ] **SHARED-02**: ClaudeIntegration có thể share (cùng Anthropic API key) hoặc isolate per bot
- [ ] **SHARED-03**: Rate limiter global (tổng tất cả bots) hoặc per-bot tùy config
- [ ] **SHARED-04**: SecurityValidator shared global (cùng rules cho tất cả bots)

### COMMANDS — Bot Management

- [ ] **CMD-01**: `/list_bots` — danh sách bots đang chạy + status
- [ ] **CMD-02**: `/status` command hiện tại hiển thị đúng bot đang tương tác
- [ ] **CMD-03**: Audit log ghi lại bot_id cho mọi actions

### BACKWARD (Integration)

- [ ] **BACK-01**: Single-bot mode (config hiện tại) vẫn hoạt động không thay đổi

---

## v2 Requirements (Deferred)

### DYNAMIC — Dynamic Bot Management

- **DYN-01**: Thêm/bớt bot runtime (không cần restart)
- **DYN-02**: Admin dashboard quản lý bots qua Telegram
- **DYN-03**: Auto-scale bot instances dựa trên load

### PER-BOT — Per-Bot Customization

- **PER-01**: Mỗi bot có system prompt riêng
- **PER-02**: Mỗi bot có tool allowlist/disallowlist riêng
- **PER-03**: Mỗi bot có feature flags riêng
- **PER-04**: Mỗi bot có rate limit riêng

### CROSS-BOT — Cross-Bot Features

- **CROSS-01**: User migration giữa các bots
- **CROSS-02**: Session sharing giữa bots (optional)
- **CROSS-03**: Aggregate cost tracking (tất cả bots)

---

## Out of Scope

| Feature | Reason |
|---------|--------|
| Multi-process deployment (mỗi bot process riêng) | Overkill cho scale hiện tại, asyncio đủ |
| PostgreSQL migration | SQLite vẫn đủ cho <50 bots |
| Load balancing across bots | Mỗi bot là separate Telegram entity — không cần LB |
| Bot cloning từ template | Hữu ích nhưng không blocking v1 |

---

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| CONF-01 | Phase 8 | Pending |
| CONF-02 | Phase 8 | Pending |
| CONF-03 | Phase 8 | Pending |
| CONF-04 | Phase 8 | Pending |
| STOR-01 | Phase 9 | Pending |
| STOR-02 | Phase 9 | Pending |
| STOR-03 | Phase 9 | Pending |
| STOR-04 | Phase 9 | Pending |
| STOR-05 | Phase 9 | Pending |
| BACK-02 | Phase 9 | Pending |
| BACK-03 | Phase 9 | Pending |
| BACK-04 | Phase 9 | Pending |
| FAC-01 | Phase 10 | Pending |
| FAC-02 | Phase 10 | Pending |
| FAC-03 | Phase 10 | Pending |
| FAC-04 | Phase 10 | Pending |
| FAC-05 | Phase 10 | Pending |
| SHARED-01 | Phase 10 | Pending |
| SHARED-02 | Phase 10 | Pending |
| SHARED-03 | Phase 10 | Pending |
| SHARED-04 | Phase 10 | Pending |
| CMD-01 | Phase 10 | Pending |
| CMD-02 | Phase 10 | Pending |
| CMD-03 | Phase 10 | Pending |
| BACK-01 | Phase 10 | Pending |

**Coverage:**
- v1 requirements: 25 total
- Mapped to phases: 25
- Unmapped: 0 ✓

---
*Requirements defined: 2026-04-10*
*Last updated: 2026-04-10 after phase split*
