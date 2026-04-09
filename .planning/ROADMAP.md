# Roadmap: Claude Code Telegram Bot — CLI Relay

## Overview

Biến Telegram bot thành **CLI relay** — user trải nghiệm gần bằng terminal trực tiếp. Trọng tâm: streaming real-time (hybrid UX), tool call visibility, plan/act mode separation, mid-stream interrupt. Hook system và custom tools là nền tảng phụ trợ. Authentication flow và agentic parity là yêu cầu hoàn thiện.

Mỗi phase độc lập ship được — bot measurable improvement sau mỗi phase.

## Phases

- [ ] **Phase 1: Real-time Streaming Core** — Draft message streaming, thinking blocks, tool call visibility
- [ ] **Phase 2: Plan/Act Mode + Interrupt** — Mode separation, mid-stream interrupt, session state preservation
- [ ] **Phase 3: Hooks + Custom Tools** — PreToolUse/PostToolUse hooks, custom Telegram tool registration
- [ ] **Phase 4: Auth Flow + Agentic Parity** — Authentication UX, agentic mode capabilities match classic

## Phase Details

### Phase 1: Real-time Streaming Core
**Goal:** User thấy Claude đang làm gì real-time — thinking blocks, tool calls, draft text updates — như terminal scroll
**Depends on**: Nothing (first phase)
**Requirements**: R1, R2
**Success Criteria** (what must be TRUE):
  1. Draft message được tạo và update liên tục khi Claude generate (thinking blocks visible)
  2. Tool calls hiển thị real-time: tên tool, input summary, status (running/done)
  3. Final text output gửi dưới dạng chunked messages (không phải 1 tin nhắn khổng lồ)
  4. UX hybrid hoạt động: draft cho thinking/tools, chunked cho final text
  5. **CRITICAL FIX**: Claude AskUserQuestion tool hiển thị inline keyboard cho user chọn trên Telegram
  6. **CRITICAL FIX**: Tool permission requests — user được hỏi approve/deny thay vì silent deny
  7. **CRITICAL FIX**: Thinking blocks phân biệt rõ ràng với normal text (🧠 indicator, style khác)
  8. **CRITICAL FIX**: Timeout >300s — user nhận status updates mỗi 30s biết bot vẫn chạy, timeout configurable
  9. **CRITICAL FIX**: "Task completed" chính xác — verify tool output, phân biệt success/no-output/error
  10. SDK buffer không overflow với sessions lớn (`max_buffer_size=10MB`)
  11. Budget config đúng: `max_budget_usd=None` khi không có config (không phải `0` blocking)
  12. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: TBD

Plans:
- [ ] 01-01: Draft streaming engine — tạo draft message, update liên tục qua Telegram editMessageText
- [ ] 01-02: Thinking blocks separate display — tách ThinkingBlock khỏi TextBlock trong `_handle_stream_message`, hiển thị với 🧠 indicator trong `_format_progress_update`
- [ ] 01-03: Tool call visibility — intercept tool call events, hiển thị real-time trong draft
- [ ] 01-04: **Fix AskUserQuestion tool** — intercept `AskUserQuestion` tool calls trong stream handler, hiển thị inline keyboard với options, chờ user chọn → gửi tool response lại cho Claude
- [ ] 01-05: **Fix tool permission ask** — sửa `can_use_tool` callback: thay vì silent deny, gửi `ToolApprovalRequest` event → hiển thị inline keyboard "Approve/Deny" → chờ user response với timeout
- [ ] 01-06: Chunked final output — chia final text thành chunks, gửi riêng biệt
- [ ] 01-07: **Fix 300s timeout UX** — (a) Heartbeat status updates mỗi 30s cho user biết bot vẫn chạy, (b) Configurable timeout qua `.env` (tăng lên 900s), (c) Progress indicator khi tool đang chạy lâu
- [ ] 01-08: **Fix false "Task completed"** — (a) Verify tool output trước khi báo success, (b) Phân biệt "completed with output" vs "completed but no output" vs "completed with errors", (c) Post-task file verification cho Write/Bash tools
- [ ] 01-09: **Fix max_buffer_size overflow** — Thêm `max_buffer_size=10MB` vào `ClaudeAgentOptions`, tránh overflow error cho sessions lớn
- [ ] 01-10: **Fix max_budget_usd=0 blocking** — Khi config không có `max_cost_per_request`, set `max_budget_usd=None` thay vì `0` (0 = SDK block mọi chi tiêu)

### Phase 2: Plan/Act Mode + Interrupt
**Goal:** Tách biệt plan/act mode rõ ràng, user có thể interrupt bất cứ lúc nào như Ctrl+C
**Depends on**: Phase 1 (streaming infrastructure needed for interrupt)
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
- [ ] 02-01: Plan/Act mode state management — lưu mode trong user_data, indicator UI
- [ ] 02-02: Plan mode handler — Claude output plan without tool execution
- [ ] 02-03: Mid-stream interrupt — stop button, graceful cancellation, session preservation
- [ ] 02-04: Mode transition UX — notify user khi chuyển mode, inline keyboard toggle

### Phase 3: Hooks + Custom Tools
**Goal:** Hook system intercept tool calls, đăng ký custom Telegram tools cho Claude
**Depends on**: Phase 1 (tool call visibility infrastructure)
**Requirements**: R5, R6
**Success Criteria** (what must be TRUE):
  1. PreToolUse hook fires trước khi tool chạy — có thể approve/deny
  2. PostToolUse hook fires sau khi tool chạy — log usage, gửi notification
  3. Custom tools đăng ký được với SDK (send_poll, pin_message, v.v.)
  4. Custom tools xuất hiện trong danh sách available tools của Claude
  5. Hook + custom tool integration: custom tools cũng được intercept bởi hooks
**Plans**: TBD

Plans:
- [ ] 03-01: Hook system core — PreToolUse/PostToolUse registration và execution pipeline
- [ ] 03-02: Hook notifications — gửi Telegram notification khi tool used
- [ ] 03-03: Custom tools registration — register Telegram-specific tools với SDK
- [ ] 03-04: Hook-custom tool integration — hooks intercept cả custom tools

### Phase 4: Auth Flow + Agentic Parity
**Goal:** Authentication UX mượt mà, agentic mode đầy đủ capabilities như classic
**Depends on**: Phase 2 (mode infrastructure), Phase 3 (hooks maturity)
**Requirements**: R7, R8
**Success Criteria** (what must be TRUE):
  1. User initiates auth từ Telegram → browser OAuth flow (hoặc guided API key setup)
  2. Guided setup flow khi không phát hiện API key/credentials
  3. Agentic mode hỗ trợ đủ commands như classic mode
  4. Agentic mode dùng được streaming + interrupt từ Phase 1-2
  5. Không regression: classic mode vẫn hoạt động bình thường
**Plans**: TBD

Plans:
- [ ] 04-01: Auth flow — browser OAuth hoặc guided API key setup từ Telegram
- [ ] 04-02: Agentic mode expansion — audit và fill gaps vs classic mode
- [ ] 04-03: Agentic streaming integration — áp dụng streaming/interupt vào agentic mode

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Real-time Streaming Core | 0/10 | Not started | - |
| 2. Plan/Act Mode + Interrupt | 0/4 | Not started | - |
| 3. Hooks + Custom Tools | 0/4 | Not started | - |
| 4. Auth Flow + Agentic Parity | 0/3 | Not started | - |

## Coverage Validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| R1: Real-time streaming (hybrid UX) | Phase 1 | Pending |
| R2: Tool call visibility | Phase 1 | Pending |
| R3: Plan/Act mode separation | Phase 2 | Pending |
| R4: Mid-stream interrupt | Phase 2 | Pending |
| R5: Hook system | Phase 3 | Pending |
| R6: Custom tools registration | Phase 3 | Pending |
| R7: Authentication flow | Phase 4 | Pending |
| R8: Agentic mode parity | Phase 4 | Pending |

**Mapped: 8/8 ✓** — All Active requirements assigned, no orphans.
