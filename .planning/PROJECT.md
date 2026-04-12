# Project: Multi-Agent Coordination Architecture

## What This Is

Mở rộng hệ thống multi-bot hiện tại (`config/multi-bot.yaml`) từ 4 bot độc lập → thành kiến trúc **coordinator-worker** có điều phối, status reporting, và recovery.

**Core value:** Các agent hiện tại (Boss, Coder, Researcher, QA) hoạt động độc lập → cần cơ chế điều phối để Boss phân công task, theo dõi progress, và recovery khi agent khác fail.

## Existing Architecture

Hiện tại có 4 bot độc lập trong `config/multi-bot.yaml`:

| Bot | Token | Directory | Role hiện tại |
|-----|-------|-----------|---------------|
| **boss** | `8525175038:...` | `D:\autobot\boss_agent` | Boss Agent — độc lập |
| **coder** | `8676031723:...` | `D:\autobot\coder_agent` | Coder Agent — độc lập |
| **researcher** | `8535185689:...` | `D:\autobot\researcher_agent` | Researcher Agent — độc lập |
| **qa** | `8592275637:...` | `D:\autobot\qa_agent` | QA Agent — độc lập |

## Target Architecture

```
┌─────────────────────────────────────────┐
│         BOSS AGENT (Coordinator)        │
│  - Nhận task từ user                    │
│  - Phân công task → worker agents       │
│  - Monitor status mọi worker            │
│  - Recovery khi worker fail/stall      │
│  - Báo cáo progress cho user            │
└────────────┬────────────┬───────────────┘
             │            │
      ┌──────▼──────┐ ┌───▼──────────┐  ┌──────────────┐
      │ CODER AGENT │ │ RESEARCHER   │  │   QA AGENT   │
      │ Skill: code │ │ Skill: research│  │ Skill: test  │
      │ Role: dev   │ │ Role: research │  │ Role: qa     │
      └─────────────┘ └──────────────┘  └──────────────┘
```

## Key Design Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Boss → Coordinator | Tận dụng bot hiện tại, không tạo mới | Boss agent giữ nguyên, thêm coordination logic |
| Worker agents giữ nguyên token | Không phá vỡ existing setup | Chỉ thêm communication layer giữa các bot |
| Communication qua Telegram API | Đơn giản, không cần message broker | Boss nhắn trực tiếp tới worker bots |
| Status reporting via shared state | Durable, observable | JSON status files trong shared directory |
| Recovery bằng re-dispatch | Đơn giản nhất | Boss re-dispatch task tới worker khác |

## Requirements

### Validated

- ✓ Multi-bot config loading (`config/multi-bot.yaml`) — existing
- ✓ 4 bot instances với token riêng — existing
- ✓ Each bot có approved_directory riêng — existing

### Active

- [ ] REQ-01: Boss agent nhận task từ user và dispatch tới worker agents qua Telegram API
- [ ] REQ-02: Worker agents có isolated skill sets và role definitions (từ multi-bot config)
- [ ] REQ-03: Real-time status reporting — Boss biết state của mọi worker
- [ ] REQ-04: Recovery mechanism — Boss detect worker fail/stall và re-dispatch task
- [ ] REQ-05: Task queue với priority — tasks queued, dispatch theo priority và agent availability
- [ ] REQ-06: Agent lifecycle management — spawn, monitor health, graceful shutdown
- [ ] REQ-07: Structured result reporting — workers trả về kết quả có cấu trúc cho Boss
- [ ] REQ-08: Timeout handling — Boss kill task sau configurable timeout
- [ ] REQ-09: Skill registry — workers declare capabilities, Boss route task accordingly
- [ ] REQ-10: Audit log — mọi dispatch, completion, failure, recovery được record

### Out of Scope

- Thêm bot mới (giữ nguyên 4 bots hiện tại)
- Thay đổi token hoặc directory của bots hiện tại
- Message queue infrastructure (dùng Telegram API trực tiếp)
- Multi-machine distributed execution (single machine cho v1)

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
*Last updated: 2026-04-10 — Extended from existing multi-bot.yaml architecture*
