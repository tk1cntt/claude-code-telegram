# Claude Code Telegram Bot — Feature Parity

## What This Is

Bổ sung các tính năng mà Claude CLI terminal có đầy đủ nhưng bot Telegram SDK chưa đáp ứng được hết. Hiện tại bot đã chạy qua `claude-agent-sdk` với session management, streaming, và cost tracking — còn thiếu hooks (PreToolUse/PostToolUse), custom tools, plan mode UX riêng, authentication flow mượt như CLI (`claude login` browser OAuth), và agentic mode còn ít command hơn classic.

## Core Value

Bot Telegram phải có trải nghiệm Claude Code gần bằng CLI — user không phải hy sinh tính năng khi dùng qua Telegram.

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

- [ ] **R1: Hook system** — Đăng ký PreToolUse và PostToolUse hooks để bot có thể: (a) intercept tool calls trước khi chạy, (b) ghi log sau khi tool chạy, (c) gửi notification cho user về tool usage
- [ ] **R2: Custom tools registration** — Cho phép đăng ký custom tools cho Claude Agent SDK, ví dụ Telegram-specific tools (send_poll, pin_message, v.v.)
- [ ] **R3: Plan mode UX** — Tách biệt plan mode với act mode: hiển thị UI khác nhau, có indicator rõ ràng, hỗ trợ EnterPlanMode/ExitPlanMode đúng cách
- [ ] **R4: Authentication flow** — Hỗ trợ ít nhất 1 trong 2: (a) Browser OAuth như `claude login`, (b) Tự động phát hiện và hướng dẫn setup ANTHROPIC_API_KEY khi chưa có
- [ ] **R5: Agentic mode parity** — Mở rộng agentic mode để có đủ command và trải nghiệm tương đương classic mode (hoặc hợp nhất 2 mode nếu hợp lý)
- [ ] **R6: Interactive streaming UX** — Gửi draft message real-time khi Claude đang suy nghĩ (thinking blocks), hỗ trợ interrupt mid-stream từ Telegram

### Out of Scope

- Thay thế Telegram bằng interactive terminal thật — hạn chế inherent của Telegram API
- Tách thành 2 bot riêng biệt — giữ 1 bot với 2 mode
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
| Agentic mode là primary focus | Ít overhead, phù hợp với Telegram UX hơn | — Pending |
| Ship từng tính năng riêng lẻ (không bundle) | Tránh PR quá lớn như #167, #152 | — Pending |
| `can_use_tool` callback hiện tại là đủ cho MVP hooks | SDK đã có, chỉ cần expose và mở rộng | ⚠️ Revisit |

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
