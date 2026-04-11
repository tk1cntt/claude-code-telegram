# Roadmap: Claude Code Telegram Bot — CLI Relay

## Overview

Biến Telegram bot thành **CLI relay** — user trải nghiệm gần bằng terminal trực tiếp. Trọng tâm: streaming real-time (hybrid UX), tool call visibility, plan/act mode separation, mid-stream interrupt.

Mỗi phase độc lập ship được — bot measurable improvement sau mỗi phase. **Phase được chia nhỏ** (2-4 plans) để dễ ship, dễ test, dễ rollback.

## Phases

- [ ] **Phase 1: SDK Config Fixes** — Quick wins: buffer size + budget config
- [ ] **Phase 2: Streaming Core** — Draft message, thinking blocks, tool visibility, chunked output
- [ ] **Phase 3: Interactive UX** — AskUserQuestion inline keyboard, tool permission ask
- [x] **Phase 4: Reliability** — Timeout heartbeat, false completion detection
- [x] **Phase 5: Plan/Act Mode + Interrupt** — Mode separation, mid-stream Ctrl+C
- [x] **Phase 6: Hooks + Custom Tools** — PostToolUse logging, custom Telegram tools
- [x] **Phase 7: Auth Flow + Agentic Parity** — Agentic commands, custom tools, plan mode
- [ ] **Phase 7.2: Group @mention response with allowed user IDs** (INSERTED) — Bot listens for @botname mentions in groups, responds only to allowed users
- [ ] **Phase 8: Multi-Bot Architecture** — YAML multi-bot config, BotManager factory, storage multi-tenancy, backward compatible

## Phase Details

### Phase 1: SDK Config Fixes
**Goal:** Fix 2 SDK config bugs có thể ship trong 1 commit — zero risk, high value
**Depends on**: Nothing
**Requirements**: R1 (partial)
**Success Criteria** (what must be TRUE):
  1. `max_buffer_size=10MB` được set trong `ClaudeAgentOptions` — không còn overflow error
  2. `max_budget_usd=None` khi config `claude_max_cost_per_request` trống — SDK không block chi tiêu
  3. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: 2 plans

Plans:
- [x] 01-01: **Fix max_buffer_size** — Thêm `max_buffer_size=10*1024*1024` vào `ClaudeAgentOptions` trong `sdk_integration.py`
- [x] 01-02: **Fix max_budget_usd** — Set `max_budget_usd=config.claude_max_cost_per_request or None` thay vì luôn truyền value (0 block mọi chi tiêu)

### Phase 2: Streaming Core
**Goal:** User thấy Claude đang làm gì real-time — thinking, tools, text — như terminal scroll
**Depends on**: Nothing (có thể chạy song song Phase 1)
**Requirements**: R1, R2
**Success Criteria** (what must be TRUE):
  1. Draft message được tạo và update liên tục khi Claude generate (editMessageText)
  2. Thinking blocks hiển thị riêng với 🧠 indicator — phân biệt với normal text
  3. Tool calls hiển thị real-time: tên tool, input summary, status (running/done)
  4. Final text output gửi dưới dạng chunked messages (không phải 1 tin nhắn khổng lồ)
  5. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: 4 plans

Plans:
- [x] 02-01: Draft streaming engine — Upgrade DraftStreamer from sendMessageDraft to sendMessage + editMessageText pattern; create/update/finalize lifecycle; rate limiting; wire into orchestrator
- [x] 02-02: Thinking blocks separate display — Add `thinking` field to StreamUpdate; separate ThinkingBlock from TextBlock in `_handle_stream_message`; 🧠 indicator in progress + draft
- [x] 02-03: Tool call visibility — Tool input summaries with secret redaction; 🔧 indicator in progress updates; running tool state tracking in draft stream
- [x] 02-04: Chunked final output — `chunk_message_by_paragraphs()` utility; paragraph/code-block/sentence-aware splitting; wired into ResponseFormatter

### Phase 3: Interactive UX
**Goal:** Claude cần user confirm → bot hiển thị inline keyboard thay vì silent fail/hang
**Depends on**: Phase 2 (streaming infrastructure để intercept tool calls)
**Requirements**: R1, R2
**Success Criteria** (what must be TRUE):
  1. AskUserQuestion tool calls hiển thị inline keyboard với các options trên Telegram
  2. User chọn option → bot gửi tool response lại cho Claude → Claude tiếp tục
  3. Tool permission: `can_use_tool` chỉ deny khi vi phạm security (path traversal, dangerous commands) — KHÔNG yêu cầu user approve cho tool bình thường
  4. Timeout 30s nếu user không phản hồi AskUserQuestion → notify Claude
  5. Không regression: classic mode vẫn hoạt động bình thường, YOLO flow không bị chặn
**Plans**: 2 plans

Plans:
- [x] 03-01: **Fix AskUserQuestion tool** — intercept tool calls trong stream handler, tạo inline keyboard, chờ user chọn → gửi tool response
- [x] 03-02: Tool permission: `can_use_tool` chỉ deny security violations — KHÔNG hỏi user approve

### Phase 4: Reliability
**Goal:** User luôn biết bot còn sống — task lâu không timeout silent, completion message chính xác
**Depends on**: Phase 2 (streaming data để check tool output)
**Requirements**: R1, R2
**Success Criteria** (what must be TRUE):
  1. Heartbeat status updates mỗi 30s cho user biết bot vẫn chạy (vượt qua 300s)
  2. Configurable timeout qua `.env` — default tăng từ 300s lên 900s
  3. Progress indicator hiển thị khi tool đang chạy lâu ("⏳ Bash đang chạy: downloading data...")
  4. "Task completed" chính xác — verify tool output trước khi báo success
  5. Phân biệt rõ: "✅ Completed" vs "⚠️ No output produced" vs "❌ Completed with errors"
  6. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: 2 plans

Plans:
- [x] 04-01: **Fix timeout UX** — Heartbeat status mỗi 30s, configurable timeout via .env, progress indicator cho long-running tools
- [x] 04-02: **Fix false completion** — Verify tool output, ToolResult error detection, post-task file check cho Write/Bash

### Phase 5: Plan/Act Mode + Interrupt
**Goal:** Tách biệt plan/act mode rõ ràng, user có thể interrupt bất cứ lúc nào như Ctrl+C
**Depends on**: Phase 2 (streaming infrastructure), Phase 4 (reliability patterns)
**Requirements**: R3, R4
**Success Criteria** (what must be TRUE):
  1. Bot hiển thị clear indicator đang ở plan mode hay act mode (inline button, status text)
  2. `/plan` command vào plan mode, `/act` command vào act mode
  3. Plan mode: Claude output kế hoạch, KHÔNG chạy tools
  4. Act mode: Claude thực thi bình thường
  5. User nhấn Stop button → Claude dừng generation gracefully, session state giữ nguyên
  6. Interrupt không làm mất context — có thể continue sau đó
**Plans**: 4 plans

Plans:
- [x] 05-01: Plan/Act mode state management — lưu mode trong user_data, indicator UI
- [x] 05-02: Plan mode handler — Claude output plan without tool execution
- [x] 05-03: Mid-stream interrupt — stop button, graceful cancellation, session preservation
- [x] 05-04: Mode transition UX — notify user khi chuyển mode, inline keyboard toggle

### Phase 6: Hooks + Custom Tools
**Goal:** Hook system intercept tool calls cho logging/notification, đăng ký custom Telegram tools cho Claude
**Depends on**: Phase 1 (tool call visibility infrastructure)
**Requirements**: R5, R6
**Design principle:** Telegram là YOLO medium — hooks chỉ dùng cho **logging/notification**, KHÔNG yêu cầu user approve mỗi tool call
**Success Criteria** (what must be TRUE):
  1. PostToolUse hook fires sau khi tool chạy — log usage, gửi summary notification (không chặn)
  2. Custom tools đăng ký được với SDK (send_poll, pin_message, v.v.)
  3. Custom tools xuất hiện trong danh sách available tools của Claude
  4. PreToolUse hook chỉ dùng cho **security rules** (path validation, dangerous commands) — NOT user approval
  5. Không regression: classic mode vẫn hoạt động bình thường, YOLO flow không bị chặn
**Plans**: 4 plans

Plans:
- [x] 06-01: Hook system core — PreToolUse/PostToolUse registration via SDK hooks API, security validation + logging, wired into ClaudeAgentOptions
- [x] 06-02: Hook notifications — debounced Telegram summary after tool turn, verbose-level control, secret redaction
- [x] 06-03: Custom tools registration — send_poll, pin_message, unpin_message with input validation, TelegramToolRegistry, SDK allowed_tools integration
- [x] 06-04: Hook-custom tool integration — PreToolUse validates custom tool inputs, PostToolUse logs custom tools, end-to-end pipeline tests

### Phase 7: Auth Flow + Agentic Parity
**Goal:** Authentication UX mượt mà, agentic mode đầy đủ capabilities như classic
**Depends on**: Phase 5 (mode infrastructure), Phase 6 (hooks maturity)
**Requirements**: R7, R8
**Success Criteria** (what must be TRUE):
  1. User initiates auth từ Telegram → browser OAuth flow (hoặc guided API key setup)
  2. Guided setup flow khi không phát hiện API key/credentials
  3. Agentic mode hỗ trợ đủ commands như classic mode
  4. Agentic mode dùng được streaming + interrupt từ Phase 2-4
  5. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: 3 plans

Plans:
- [x] 07-01: Auth flow — browser OAuth hoặc guided API key setup từ Telegram
- [x] 07-02: Agentic mode expansion — audit và fill gaps vs classic mode
- [x] 07-03: Agentic streaming integration — áp dụng streaming/interrupt vào agentic mode

### Phase 07.3: CLI vs SDK Analysis (INSERTED)

**Goal:** Investigate differences between real Claude CLI and SDK bundled CLI, provide solution
**Requirements**: TBD
**Depends on:** Phase 7
**Plans:** 0 plans

Plans:
- [ ] TBD (run /gsd-plan-phase 07.3 to break down)

### Phase 7.2: Group @mention response with allowed user IDs
**Goal:** Bot lắng nghe @botname mentions trong nhóm, chỉ trả lời người dùng được phép
**Depends on**: Phase 7
**Requirements**: TBD
**Success Criteria** (what must be TRUE):
  1. Bot phản hồi @botname mentions trong group/supergroup chats
  2. Chỉ người dùng trong `allowed_group_users` mới kích hoạt được bot
  3. Người không được phép bị ignore silently (không reply, chỉ log)
  4. @botname prefix bị loại bỏ trước khi gửi cho Claude
  5. Bot luôn quote reply trong nhóm (bất kể reply_quote setting)
  6. Auth middleware bỏ qua group chats (không chặn bằng session auth)
  7. Không regression: private chat handling không thay đổi
**Plans**: 2 plans

Plans:
- [ ] 07.2-01 — Auth middleware skip for group chats (bypass session auth, gate by allowed_group_users in handler)
- [ ] 07.2-02 — Group mention handler + registration (filters.Mention + ChatType.GROUPS, @botname stripping, Claude routing)

### Phase 8: Multi-Bot Config Layer
**Goal:** YAML config định nghĩa nhiều bots, Settings factory per-bot, backward compatible single-mode
**Depends on**: Phase 7 (agentic parity maturity)
**Requirements**: CONF-01..04, BACK-01
**Success Criteria** (what must be TRUE):
  1. YAML config file định nghĩa được 2+ bots (token, username, approved_directory per bot)
  2. Settings factory tạo Settings instance per-bot từ YAML
  3. Single-bot mode (env vars hiện tại) vẫn hoạt động không thay đổi
  4. Config validation báo lỗi rõ ràng khi thiếu required fields
  5. Không thay đổi runtime — chỉ config layer, không start thêm bot nào
**Plans**: 3 plans

Plans:
- [ ] 08-01 — MultiBotConfig model + YAML loader: Pydantic model cho danh sách bots, YAML parser với validation, error messages rõ ràng
- [ ] 08-02 — Settings factory: `create_settings_for_bot()` factory method, per-bot Settings instances, config schema validation
- [ ] 08-03 — Backward-compatible fallback: Single-bot mode từ env vars vẫn hoạt động, migration guide, unit tests cho cả 2 modes

### Phase 9: Storage Multi-Tenancy
**Goal:** bot_id isolation trong SQLite — sessions, users, messages, audit logs phân biệt theo bot
**Depends on**: Phase 8 (config layer — cần bot_id từ config)
**Requirements**: STOR-01..05, BACK-02..04
**Success Criteria** (what must be TRUE):
  1. ALTER TABLE migration thêm `bot_id` vào: `users`, `sessions`, `messages`, `audit_log`, `tool_usage`
  2. Migration idempotent — chạy lại không lỗi, không phá dữ liệu hiện tại
  3. Tất cả repository queries filter theo `bot_id` — user trên bot A không thấy session bot B
  4. Cost tracking phân biệt per-bot + per-user
  5. Single-bot mode vẫn hoạt động (bot_id default = "default")
**Plans**: 3 plans

Plans:
- [ ] 09-01 — Database migration: ALTER TABLE scripts cho 5 bảng, idempotent checks, bot_id default value, migration runner trong Storage init
- [ ] 09-02 — Repository pattern update: Thêm `bot_id` param vào tất cả repository methods (users, sessions, messages, audit_log, tool_usage), default value cho backward compat
- [ ] 09-03 — Session isolation + cost tracking: SessionManager scoped theo bot_id, cost tracking per-bot, unit tests isolation giữa 2 bots

### Phase 10: BotManager + Shared Infrastructure + Commands
**Goal:** BotManager factory quản lý N bot instances, shared infra routing, bot management commands, integration test
**Depends on**: Phase 8 (config), Phase 9 (storage)
**Requirements**: FAC-01..05, SHARED-01..04, CMD-01..03, BACK-01
**Success Criteria** (what must be TRUE):
  1. BotManager create/start/stop được N ClaudeCodeBot instances trong cùng event loop
  2. Mỗi bot có Application, MessageOrchestrator, SessionManager riêng
  3. Startup/shutdown tuần tự — init tất cả → start tất cả → stop có thứ tự
  4. EventBus routing với bot_id, shared ClaudeIntegration, shared SecurityValidator
  5. `/list_bots` command hiển thị status từng bot (running/stopped/error)
  6. Audit log ghi bot_id cho mọi actions
  7. Integration test: 2 bots chạy song song, nhận message độc lập
  8. Backward compat test: single-bot mode không thay đổi behavior
**Plans**: 5 plans

Plans:
- [x] 10-01 — BotManager core: `BotManager` class, per-bot `ClaudeCodeBot` + `Application` creation, lifecycle management (start/stop/health)
- [x] 10-02 — Startup/shutdown sequencing: Ordered init → start → stop, error handling (1 bot fail không crash các bot khác), graceful shutdown
- [x] 10-03 — Shared infrastructure: EventBus routing with bot_id, shared ClaudeIntegration factory, global/per-bot rate limiter, shared SecurityValidator
- [x] 10-04 — Management commands + audit: `/list_bots` command, bot_id in audit logs, per-bot status in `/status`, health check endpoint
- [x] 10-05 — Integration + backward-compat tests: 2 bots running test, independent message handling, single-bot mode regression test

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 7.2 → 8 → 9 → 10

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. SDK Config Fixes | 2/2 | ✅ Complete | 2026-04-09 |
| 2. Streaming Core | 4/4 | ✅ Complete | 2026-04-09 |
| 3. Interactive UX | 2/2 | ✅ Complete | 2026-04-09 |
| 4. Reliability | 2/2 | ✅ Complete | 2026-04-09 |
| 5. Plan/Act Mode + Interrupt | 4/4 | ✅ Complete | 2026-04-09 |
| 6. Hooks + Custom Tools | 4/4 | ✅ Complete | 2026-04-09 |
| 7. Auth Flow + Agentic Parity | 3/3 | ✅ Complete | 2026-04-09 |
| 7.2. Group @mention response | 0/2 | Planned | — |
| 8. Multi-Bot Config Layer | 0/3 | Planned | — |
| 9. Storage Multi-Tenancy | 0/3 | Planned | — |
| 10. BotManager + Integration | 5/5 | Complete    | 2026-04-11 |

## Coverage validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| R1: Real-time streaming (hybrid UX) | Phase 2, 3 | Pending |
| R2: Tool call visibility | Phase 2 | Pending |
| R3: Plan/Act mode separation | Phase 5 | Pending |
| R4: Mid-stream interrupt | Phase 5 | Pending |
| R5: Hook system | Phase 6 | Pending |
| R6: Custom tools registration | Phase 6 | Pending |
| R7: Authentication flow | Phase 7 | Pending |
| R8: Agentic mode parity | Phase 7 | Pending |
| CONF-01..04: Multi-Bot Config | Phase 8 | Pending |
| BACK-01: Single-bot backward compat (config) | Phase 8 | Pending |
| STOR-01..05: Storage Multi-Tenancy | Phase 9 | Pending |
| BACK-02..04: Backward compat (storage) | Phase 9 | Pending |
| FAC-01..05: Bot Factory | Phase 10 | Pending |
| SHARED-01..04: Shared Infrastructure | Phase 10 | Pending |
| CMD-01..03: Bot Management Commands | Phase 10 | Pending |
| BACK-01: Backward compat (integration) | Phase 10 | Pending |

**Mapped: 8 original + 25 multi-bot = 33 total** — All requirements assigned, no orphans.
