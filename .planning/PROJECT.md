# Claude Code Telegram Bot — CLI Relay

## What This Is

Telegram relay app trung chuyển giữa user và Claude CLI sao cho trải nghiệm **gần bằng dùng terminal trực tiếp**. Bot không chỉ là request/response — nó stream real-time, hiển thị thinking blocks, tool calls đang chạy, cho phép interrupt giữa chừng, và tách biệt plan/act mode rõ ràng. UX model: **hybrid** — draft message cho thinking/tool calls, chunked messages cho final text output.

**Hướng phát triển:** Multi-Bot Architecture — vận hành nhiều Telegram bot từ một codebase duy nhất, mỗi bot độc lập config/session/users nhưng shared infrastructure.

## Core Value

User không cảm thấy đang dùng bot Telegram — họ cảm thấy như đang ngồi trước terminal với Claude CLI.

## Requirements

### Validated

- ✓ Telegram bot classic + agentic mode — existing
- ✓ Session management với SQLite persistence — existing
- ✓ Streaming progress updates — existing
- ✓ Tool allowlist/disallowlist via SDK — existing
- ✓ `can_use_tool` pre-execution validation — existing (PR #56)
- ✓ Sandbox mode — existing
- ✓ Cost tracking (per-user + per-request) — existing
- ✓ Project threads (private topics mode) — existing
- ✓ Git integration handler — existing
- ✓ Scheduler với APScheduler — existing
- ✓ Voice transcription (Mistral/OpenAI/whisper.cpp) — existing
- ✓ MCP server configuration — existing
- ✓ Image/screenshot handling — existing
- ✓ File upload + archive extraction — existing
- ✓ Quick actions + conversation mode — existing

### Active

- [ ] **R1: Real-time streaming (hybrid UX)** — Draft message cập nhật liên tục khi Claude đang generate (thinking blocks, tool calls), chunked messages cho final text output. User thấy tiến trình như terminal scroll.
- [ ] **R2: Tool call visibility** — Hiển thị tool đang chạy (tên, input, status) real-time qua Telegram. User thấy Claude đang làm gì, kết quả intermediate ra sao.
- [ ] **R3: Plan/Act mode separation** — Tách biệt rõ ràng: plan mode → Claude output kế hoạch → user review → approve → act mode → thực thi. Có indicator trực quan đang ở mode nào.
- [ ] **R4: Mid-stream interrupt** — User có thể dừng Claude bất cứ lúc nào (như Ctrl+C) qua Telegram button/command. Session state và context được giữ nguyên.
- [ ] **R5: Hook system (PreToolUse/PostToolUse)** — Đăng ký hooks để: (a) intercept tool calls trước khi chạy, (b) ghi log sau khi tool chạy, (c) gửi notification realtime về tool usage
- [ ] **R6: Custom tools registration** — Cho phép đăng ký custom tools cho Claude Agent (Telegram-specific: send_poll, pin_message, v.v.)
- [ ] **R7: Authentication flow** — Hỗ trợ ít nhất 1 trong 2: (a) Browser OAuth như `claude login`, (b) Tự động phát hiện và hướng dẫn setup ANTHROPIC_API_KEY khi chưa có
- [ ] **R8: Agentic mode parity** — Agentic mode có đủ capabilities như classic mode (hoặc hợp nhất 2 mode nếu hợp lý)

### Active (Multi-Bot Extension)

- [ ] **CONF: Multi-Bot Configuration** — YAML config định nghĩa N bots, Settings factory per-bot, backward compatible single-mode
- [ ] **FAC: BotManager Factory** — Quản lý lifecycle N bot instances trong cùng event loop
- [ ] **STOR: Storage Multi-Tenancy** — bot_id isolation cho sessions, users, messages, audit logs
- [ ] **SHARED: Shared Infrastructure** — EventBus routing, shared ClaudeIntegration, rate limiting
- [ ] **CMD: Bot Management** — `/list_bots`, per-bot status, audit logging with bot_id
- [ ] **BACK: Backward Compatibility** — Single-bot mode không thay đổi, migration an toàn

### Out of Scope

- Thay thế Telegram bằng interactive terminal thật — hạn chế inherent của Telegram API
- Multi-process deployment (mỗi bot process riêng) — asyncio đủ cho scale hiện tại
- PostgreSQL migration — SQLite đủ cho <50 bots
- Cross-bot session sharing — defer to v2
- Hỗ trợ multi-user shared sessions — mỗi user có session riêng

## Context

**Codebase hiện tại:** Python 3.11+, `python-telegram-bot` 22.6, `claude-agent-sdk` 0.1.39, `aiosqlite`, FastAPI, APScheduler. Đã merge PR #177 (background scheduled jobs), #178 (misfire_grace_time fix), #179 (vault commands menu).

**Gap analysis** từ review SDK_DUPLICATION_REVIEW.md và so sánh CLI vs Bot:

| Tính năng | CLI | Bot hiện tại |
|-----------|-----|-------------|
| Authentication | `claude login` (browser OAuth) | Cần API key hoặc CLI đã login |
| Hooks (PreToolUse, PostToolUse) | ✅ Đầy đủ | ⚠️ SDK hỗ trợ, bot chưa dùng hết |
| Custom tools | ✅ | ⚠️ SDK hỗ trợ, bot chưa register |
| Plan mode | ✅ EnterPlanMode/ExitPlanMode | ⚠️ Có trong allowed_tools, chưa có UX |
| Interactive terminal | ✅ Real-time | ⚠️ Qua Telegram, gửi/nhận message |

**Quyết kiến trúc:** Ưu tiên "ship fast, iterate later" — release tính năng cốt lõi trước, UX polish sau.

## Constraints

- **[Tech stack]**: Python 3.11+, `claude-agent-sdk` ^0.1.39 — phải tương thích với SDK hiện tại
- **[Telegram API]**: Không thể có interactive terminal thật — phải adapt qua message-based UX
- **[Backward compatibility]**: Không phá classic mode hiện tại — agentic mode là primary focus
- **[Authentication]**: Phải hỗ trợ ít nhất 1 phương thức auth mà không cần user chạy `claude login` thủ công trên server

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Dùng `claude-agent-sdk` thay vì CLI subprocess | SDK đã thay thế CLI backend (Finding 3 đã resolve) | ✓ Good |
| Hybrid UX model | Draft cho thinking/tools, chunked cho text — cân bằng giữa readability và terminal-like feel | — Pending |
| Streaming là ưu tiên số 1 | Gap lớn nhất giữa CLI và bot hiện tại | — Pending |
| `can_use_tool` callback hiện tại là đủ cho MVP hooks | SDK đã có, chỉ cần expose và mở rộng | ⚠️ Revisit |
| Ship từng tính năng riêng lẻ (không bundle) | Tránh PR quá lớn như #167, #152 | ✓ Good |
| **asyncio** đủ cho multi-bot — không cần OS threads | I/O bound workloads, GIL release trên I/O, 10-50 bots scale tốt | — Pending |
| SQLite multi-tenant (bot_id columns) — không cần DB riêng per bot | Đơn giản, consistent, đủ cho <50 bots | — Pending |
| Shared EventBus + ClaudeIntegration | Giảm memory footprint, consistent event handling | — Pending |
| YAML config > env vars cho multi-bot | Declarative, version-controlled, dễ review | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-04-09 after initialization*
