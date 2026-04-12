# Phase 09-01: Database Migration + Models

## Objective
Add `bot_id` column to all 6 SQLite tables via Migration 5 and update all 6 model dataclasses.

## Key Files Created/Modified
- `src/storage/database.py` — Added migration 5 with 6 ALTER TABLE + 4 index replacements
- `src/storage/models.py` — Added `bot_id: str = "default"` to all 6 dataclasses

## What Changed

### Migration 5 (database.py)
- Added `bot_id TEXT NOT NULL DEFAULT 'default'` to: users, sessions, messages, tool_usage, audit_log, cost_tracking
- Replaced 4 single-column indexes with composite indexes:
  - `idx_sessions_bot_user ON sessions(bot_id, user_id)`
  - `idx_messages_bot_session ON messages(bot_id, session_id)`
  - `idx_audit_log_bot_user ON audit_log(bot_id, user_id)`
  - `idx_cost_tracking_bot_user_date ON cost_tracking(bot_id, user_id, date)`
- All DROP INDEX IF EXISTS for idempotency

### Model Updates (models.py)
All 6 dataclasses now include `bot_id: str = "default"`:
- UserModel: after user_id
- SessionModel: after last_used (to maintain field ordering: required before defaults)
- MessageModel: after prompt
- ToolUsageModel: after timestamp
- AuditLogModel: after timestamp
- CostTrackingModel: after date

## Verification
- `python -c "from src.storage.models import ...; print('OK')"` → passed
- `python -c "from src.storage.database import DatabaseManager; ..."` → migration 5 found
- `grep -c "bot_id: str = \"default\"" src/storage/models.py` → 6

## Self-Check: PASSED
