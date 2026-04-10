# Phase 09-03: Session Manager + Multi-Tenant Tests

## Objective
Create SessionManager with bot_id-aware session resolution and comprehensive test suite proving multi-tenant isolation.

## Key Files Created/Modified
- `src/storage/session_manager.py` — SessionManager with bot_id-aware session resolution
- `tests/unit/test_storage/test_multi_tenant.py` — 19 isolation tests (real SQLite, no mocks)

## What Changed

### SessionManager (session_manager.py)
- `get_or_create_session()` — Resolution by (bot_id, user_id, project_path), per D-08
- `close_session()` — Scoped by (session_id, bot_id), per D-10
- `get_user_sessions()` — Lists sessions for user, scoped by bot_id
- `close_all_user_sessions()` — Bulk close for a user on specific bot
- No auto-injection of bot_id — caller responsible, per D-05

### Test Suite (test_multi_tenant.py) — 19 tests across 9 classes:
1. **TestSessionIsolationByBot** (2) — Sessions distinct per bot, reuse same bot
2. **TestUserIdentityIsolation** (2) — User records distinct per bot, cross-bot lookup returns None
3. **TestMessageIsolation** (2) — Messages visible only to own bot, nonexistent bot sees nothing
4. **TestCostTrackingIsolation** (2) — Daily costs isolated, total costs exclude other bot
5. **TestAuditLogIsolation** (1) — Audit logs visible only to own bot
6. **TestBackwardCompatibility** (2) — Default bot_id works, get_allowed_users default only
7. **TestSessionIdCollisionBetweenBots** (1) — Same session_id, different bots = different sessions
8. **TestCompositeIndexQueries** (2) — Bulk sessions across 3 bots, analytics isolated
9. **TestSessionManagerCloseSession** (4) — Close own bot, wrong bot fails, close all, doesn't affect other bot
10. **TestToolUsageIsolation** (1) — Tool usage records scoped by bot_id

## Verification
- `poetry run pytest tests/unit/test_storage/test_multi_tenant.py -v` → 19/19 passed
- `poetry run pytest tests/unit/test_storage/ -v` → 50/50 passed (no regressions)
- Python syntax valid for all files

## Self-Check: PASSED
