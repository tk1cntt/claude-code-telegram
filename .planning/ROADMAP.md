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

## Phase Details

### Phase 1: SDK Config Fixes
**Goal:** Fix 2 SDK config bugs có thể ship trong 1 commit — zero risk, high value
**Depends on**: Nothing
**Requirements**: R1 (partial)
**Success Criteria** (what must be TRUE):
  1. `max_buffer_size=10MB` được set trong `ClaudeAgentOptions` — không còn overflow error
  2. `max_budget_usd=None` khi config `claude_max_cost_per_request` trống — SDK không block chi tiêu
  3. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: TBD

Plans:
- [ ] 01-01: **Fix max_buffer_size** — Thêm `max_buffer_size=10*1024*1024` vào `ClaudeAgentOptions` trong `sdk_integration.py`
- [ ] 01-02: **Fix max_budget_usd** — Set `max_budget_usd=config.claude_max_cost_per_request or None` thay vì luôn truyền value (0 block mọi chi tiêu)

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
- [ ] 02-01: Draft streaming engine — Upgrade DraftStreamer from sendMessageDraft to sendMessage + editMessageText pattern; create/update/finalize lifecycle; rate limiting; wire into orchestrator
- [ ] 02-02: Thinking blocks separate display — Add `thinking` field to StreamUpdate; separate ThinkingBlock from TextBlock in `_handle_stream_message`; 🧠 indicator in progress + draft
- [ ] 02-03: Tool call visibility — Tool input summaries with secret redaction; 🔧 indicator in progress updates; running tool state tracking in draft stream
- [ ] 02-04: Chunked final output — `chunk_message_by_paragraphs()` utility; paragraph/code-block/sentence-aware splitting; wired into ResponseFormatter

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
**Plans**: TBD

Plans:
- [ ] 03-01: **Fix AskUserQuestion tool** — intercept tool calls trong stream handler, tạo inline keyboard, chờ user chọn → gửi tool response
- [ ] 03-02: Tool permission: `can_use_tool` chỉ deny security violations — KHÔNG hỏi user approve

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
**Plans**: TBD

Plans:
- [ ] 04-01: **Fix timeout UX** — Heartbeat status mỗi 30s, configurable timeout via .env, progress indicator cho long-running tools
- [ ] 04-02: **Fix false completion** — Verify tool output, ToolResult error detection, post-task file check cho Write/Bash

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
**Plans**: TBD

Plans:
- [ ] 05-01: Plan/Act mode state management — lưu mode trong user_data, indicator UI
- [ ] 05-02: Plan mode handler — Claude output plan without tool execution
- [ ] 05-03: Mid-stream interrupt — stop button, graceful cancellation, session preservation
- [ ] 05-04: Mode transition UX — notify user khi chuyển mode, inline keyboard toggle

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
- [ ] 06-01: Hook system core — PreToolUse/PostToolUse registration via SDK hooks API, security validation + logging, wired into ClaudeAgentOptions
- [ ] 06-02: Hook notifications — debounced Telegram summary after tool turn, verbose-level control, secret redaction
- [ ] 06-03: Custom tools registration — send_poll, pin_message, unpin_message with input validation, TelegramToolRegistry, SDK allowed_tools integration
- [ ] 06-04: Hook-custom tool integration — PreToolUse validates custom tool inputs, PostToolUse logs custom tools, end-to-end pipeline tests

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
**Plans**: TBD

Plans:
- [ ] 07-01: Auth flow — browser OAuth hoặc guided API key setup từ Telegram
- [ ] 07-02: Agentic mode expansion — audit và fill gaps vs classic mode
- [ ] 07-03: Agentic streaming integration — áp dụng streaming/interrupt vào agentic mode

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 7

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. SDK Config Fixes | 2/2 | ✅ Complete | 2026-04-09 |
| 2. Streaming Core | 4/4 | ✅ Complete | 2026-04-09 |
| 3. Interactive UX | 2/2 | ✅ Complete | 2026-04-09 |
| 4. Reliability | 2/2 | ✅ Complete | 2026-04-09 |
| 5. Plan/Act Mode + Interrupt | 4/4 | ✅ Complete | 2026-04-09 |
| 6. Hooks + Custom Tools | 4/4 | ✅ Complete | 2026-04-09 |
| 7. Auth Flow + Agentic Parity | 2/2 | ✅ Complete | 2026-04-09 |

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

**Mapped: 8/8 ✓** — All Active requirements assigned, no orphans.

### Phase 07.1: Forward unrecognized slash commands to Claude CLI (INSERTED)

**Goal:** [Urgent work - to be planned]
**Requirements**: TBD
**Depends on:** Phase 7
**Plans:** 0 plans

Plans:
- [ ] TBD (run /gsd-plan-phase 07.1 to break down)
