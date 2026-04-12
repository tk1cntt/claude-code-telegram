# Phase 10: BotManager + Shared Infrastructure + Commands - Discussion Log (Assumptions Mode)

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions captured in CONTEXT.md — this log preserves the analysis.

**Date:** 2026-04-10
**Phase:** 10-botmanager-shared-infrastructure-commands
**Mode:** assumptions
**Areas analyzed:** BotManager Architecture, Shared vs Per-Bot Services, Startup/Shutdown Error Handling, Management Commands

## Assumptions Presented

### BotManager Architecture
| Assumption | Confidence | Evidence |
|------------|-----------|----------|
| BotManager replace pattern `create_application()` trong main.py, trở thành factory mới, gọi `ClaudeCodeBot` per-bot | Confident | `src/bot/core.py` đã có ClaudeCodeBot encapsulated; `src/main.py` tạo flat dict of deps |

### Shared vs Per-Bot Services
| Assumption | Confidence | Evidence |
|------------|-----------|----------|
| Shared: EventBus, SecurityValidator, Storage. Per-bot: ClaudeIntegration, AuthManager, RateLimiter, NotificationService, FeatureRegistry, SessionManager, MessageOrchestrator | Confident | ROADMAP plan 10-03: "shared ClaudeIntegration factory" — factory để tạo, không phải shared instance |

### Startup/Shutdown Error Handling
| Assumption | Confidence | Evidence |
|------------|-----------|----------|
| Retry failed bot 3 lần với exponential backoff, sau đó partial start — các bot còn lại vẫn chạy | Likely | ROADMAP plan 10-02: "1 bot fail không crash các bot khác" — nhưng không nói retry |

### Management Commands
| Assumption | Confidence | Evidence |
|------------|-----------|----------|
| /list_bots và /status hoạt động trên bất kỳ bot nào — mỗi bot có reference tới BotManager registry | Confident | ROADMAP success criterion 5: "/list_bots command hiển thị status từng bot" — không giới hạn bot nào |

## Corrections Made

No corrections — all assumptions confirmed by user.

## Auto-Resolved

N/A — all assumptions were Confident or Likely and user confirmed.

## External Research

No external research performed — codebase provided sufficient evidence.
