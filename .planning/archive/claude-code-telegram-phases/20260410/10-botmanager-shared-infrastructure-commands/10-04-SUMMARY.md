# Plan 10-04: Management Commands + Audit — Summary

## Objective
Add `/list_bots` command, update `/status` for multi-bot awareness, and ensure audit logging includes bot_id for all actions.

## Key Files Modified
- `src/bot/orchestrator.py` — agentic_list_bots handler, enhanced agentic_status with multi-bot awareness
- `src/bot/handlers/command.py` — list_bots_command for classic mode
- `src/security/audit.py` — bot_id field on AuditEvent, bot_id param on all AuditLogger methods
- `src/bot/middleware/auth.py` — passes bot_id to log_auth_attempt
- `src/bot/middleware/security.py` — passes bot_id to all security violation and file access logs
- `src/bot/middleware/rate_limit.py` — passes bot_id to log_rate_limit_exceeded

## What Changed

### /list_bots Command (CMD-01, CMD-02)
- **Agentic mode**: `MessageOrchestrator.agentic_list_bots()` — gets BotManager from context, returns health summary or "Single-bot mode" fallback
- **Classic mode**: `list_bots_command()` in command.py — identical behavior, graceful fallback
- Registered in both agentic and classic handler lists
- Added to get_bot_commands() as `BotCommand("list_bots", "List all bots and their status")`

### /status Enhanced for Multi-bot (CMD-01)
- `agentic_status()` now checks for bot_manager:
  - Shows current bot info with health status
  - Appends all-bots health summary from `bot_manager.get_health_summary()`
  - Shows per-bot session counts from storage with arrow marker for current bot
  - Falls back to single-bot behavior (session count only) when no bot_manager
- Cost rate limit check uses bot_id-aware `get_user_status(bot_id=...)`

### Audit Logging bot_id (CMD-03)
- `AuditEvent` dataclass: added `bot_id: str = "default"` field
- All 6 AuditLogger methods now accept `bot_id: str = "default"` parameter
- All middleware audit calls pass bot_id from `context.bot_data.get("bot_id", "default")`
- All orchestrator handler audit calls pass bot_id

## Git Commits
- `17de3a6` — feat(10-04): add /list_bots command, multi-bot /status, and bot_id in audit logging

## Verification
- Python syntax valid for all modified files
- All changes backward-compatible: bot_id defaults to "default" everywhere
- Single-bot mode unchanged (bot_manager not in context → graceful fallback)

## Self-Check: PASSED
