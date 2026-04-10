"""Multi-tenant isolation tests for bot_id scoped storage.

Proves that data is properly isolated between bots at every layer:
users, sessions, messages, costs, audit logs, and tool usage.

Per D-08: Session scoped by (bot_id, user_id, project_path).
Per D-10: Session IDs from Claude SDK can collide between bots.
Per D-14/D-16: Single-bot code continues working unchanged via default bot_id.
"""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio

from src.storage.database import DatabaseManager
from src.storage.models import (
    AuditLogModel,
    CostTrackingModel,
    MessageModel,
    SessionModel,
    ToolUsageModel,
    UserModel,
)
from src.storage.repositories import (
    AnalyticsRepository,
    AuditLogRepository,
    CostTrackingRepository,
    MessageRepository,
    SessionRepository,
    ToolUsageRepository,
    UserRepository,
)
from src.storage.session_manager import SessionManager


@pytest_asyncio.fixture
async def db():
    """Fresh in-memory DB with all migrations applied."""
    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "test_multi_tenant.db"
        manager = DatabaseManager(f"sqlite:///{db_path}")
        await manager.initialize()
        yield manager
        await manager.close()


@pytest_asyncio.fixture
async def user_repo(db):
    return UserRepository(db)


@pytest_asyncio.fixture
async def session_repo(db):
    return SessionRepository(db)


@pytest_asyncio.fixture
async def message_repo(db):
    return MessageRepository(db)


@pytest_asyncio.fixture
async def cost_repo(db):
    return CostTrackingRepository(db)


@pytest_asyncio.fixture
async def audit_repo(db):
    return AuditLogRepository(db)


@pytest_asyncio.fixture
async def tool_repo(db):
    return ToolUsageRepository(db)


@pytest_asyncio.fixture
async def analytics_repo(db):
    return AnalyticsRepository(db)


@pytest_asyncio.fixture
async def session_manager(session_repo, user_repo):
    return SessionManager(session_repo, user_repo)


class TestSessionIsolationByBot:
    """Per D-08: same (user_id, project_path), different bot -> different sessions."""

    async def test_sessions_distinct_per_bot(
        self, session_manager, session_repo
    ):
        user_id = 123
        project = "/projects/test"

        session_a = await session_manager.get_or_create_session(
            user_id, project, bot_id="bot_a"
        )
        session_b = await session_manager.get_or_create_session(
            user_id, project, bot_id="bot_b"
        )

        assert session_a.session_id != session_b.session_id, \
            "Sessions must be distinct per bot (D-08)"
        assert session_a.bot_id == "bot_a"
        assert session_b.bot_id == "bot_b"
        assert session_a.user_id == session_b.user_id == user_id
        assert session_a.project_path == session_b.project_path == project

    async def test_existing_session_reused_same_bot(
        self, session_manager
    ):
        user_id = 456
        project = "/projects/reuse"

        first = await session_manager.get_or_create_session(
            user_id, project, bot_id="bot_a"
        )
        second = await session_manager.get_or_create_session(
            user_id, project, bot_id="bot_a"
        )

        assert first.session_id == second.session_id, \
            "Same bot should reuse existing active session"


class TestUserIdentityIsolation:
    """Per D-09: same telegram user through 2 bots = 2 records."""

    async def test_user_records_distinct_per_bot(self, user_repo):
        now = datetime.now(UTC)
        user_a = UserModel(
            user_id=789, bot_id="bot_a", telegram_username="testuser",
            first_seen=now, last_active=now,
        )
        user_b = UserModel(
            user_id=789, bot_id="bot_b", telegram_username="testuser",
            first_seen=now, last_active=now,
        )
        await user_repo.create_user(user_a)
        await user_repo.create_user(user_b)

        fetched_a = await user_repo.get_user(789, bot_id="bot_a")
        fetched_b = await user_repo.get_user(789, bot_id="bot_b")

        assert fetched_a is not None, "bot_a should find its user"
        assert fetched_b is not None, "bot_b should find its user"
        assert fetched_a.bot_id == "bot_a"
        assert fetched_b.bot_id == "bot_b"

    async def test_cross_bot_user_lookup_returns_none(self, user_repo):
        now = datetime.now(UTC)
        user = UserModel(
            user_id=111, bot_id="bot_a", telegram_username="only_a",
            first_seen=now, last_active=now,
        )
        await user_repo.create_user(user)

        result = await user_repo.get_user(111, bot_id="bot_b")
        assert result is None, "bot_b should NOT see bot_a's user (D-09)"


class TestMessageIsolation:
    """Messages must only be visible within the same bot scope."""

    async def test_messages_visible_only_to_own_bot(self, message_repo, session_repo):
        now = datetime.now(UTC)
        # Create two sessions with same session_id but different bots
        sess_a = SessionModel(
            session_id="shared_id", bot_id="bot_a", user_id=10,
            project_path="/p", created_at=now, last_used=now,
        )
        sess_b = SessionModel(
            session_id="shared_id", bot_id="bot_b", user_id=10,
            project_path="/p", created_at=now, last_used=now,
        )
        await session_repo.create_session(sess_a)
        await session_repo.create_session(sess_b)

        msg_a = MessageModel(
            session_id="shared_id", bot_id="bot_a", user_id=10,
            timestamp=now, prompt="from bot_a", response="resp_a",
        )
        msg_b = MessageModel(
            session_id="shared_id", bot_id="bot_b", user_id=10,
            timestamp=now, prompt="from bot_b", response="resp_b",
        )
        await message_repo.save_message(msg_a)
        await message_repo.save_message(msg_b)

        msgs_a = await message_repo.get_session_messages("shared_id", bot_id="bot_a")
        msgs_b = await message_repo.get_session_messages("shared_id", bot_id="bot_b")

        assert len(msgs_a) == 1, "Bot A should only see its own message"
        assert len(msgs_b) == 1, "Bot B should only see its own message"
        assert msgs_a[0].prompt == "from bot_a"
        assert msgs_b[0].prompt == "from bot_b"

    async def test_nonexistent_bot_sees_no_messages(self, message_repo):
        msgs = await message_repo.get_session_messages(
            "any_session", bot_id="nonexistent"
        )
        assert len(msgs) == 0, "Nonexistent bot should see no messages"


class TestCostTrackingIsolation:
    """Per D-11, D-13: per-bot cost tracking."""

    async def test_daily_costs_isolated_by_bot(self, cost_repo, user_repo):
        now = datetime.now(UTC)
        user_a = UserModel(
            user_id=20, bot_id="bot_a", first_seen=now, last_active=now,
        )
        user_b = UserModel(
            user_id=20, bot_id="bot_b", first_seen=now, last_active=now,
        )
        await user_repo.create_user(user_a)
        await user_repo.create_user(user_b)

        today = now.strftime("%Y-%m-%d")
        await cost_repo.update_daily_cost(20, 1.50, date=today, bot_id="bot_a")
        await cost_repo.update_daily_cost(20, 2.50, date=today, bot_id="bot_b")

        costs_a = await cost_repo.get_user_daily_costs(20, days=30, bot_id="bot_a")
        costs_b = await cost_repo.get_user_daily_costs(20, days=30, bot_id="bot_b")

        assert len(costs_a) >= 1, "Bot A should have cost records"
        assert len(costs_b) >= 1, "Bot B should have cost records"
        assert all(c.bot_id == "bot_a" for c in costs_a), \
            "Bot A costs must all have bot_id='bot_a'"
        assert all(c.bot_id == "bot_b" for c in costs_b), \
            "Bot B costs must all have bot_id='bot_b'"

    async def test_total_costs_excludes_other_bot(self, cost_repo, user_repo):
        now = datetime.now(UTC)
        user = UserModel(
            user_id=30, bot_id="bot_a", first_seen=now, last_active=now,
        )
        await user_repo.create_user(user)

        today = now.strftime("%Y-%m-%d")
        await cost_repo.update_daily_cost(30, 5.00, date=today, bot_id="bot_a")

        totals = await cost_repo.get_total_costs(days=30, bot_id="bot_b")
        total_cost_b = sum(r.get("daily_cost", 0) for r in totals)
        assert total_cost_b == 0, \
            "Bot B total costs should be 0 when only bot_a has data"


class TestAuditLogIsolation:
    """Audit logs must be scoped by bot_id."""

    async def test_audit_logs_visible_only_to_own_bot(self, audit_repo, user_repo):
        now = datetime.now(UTC)
        # Create users for both bots (FK requires matching user record)
        user_a = UserModel(
            user_id=40, bot_id="bot_a", first_seen=now, last_active=now,
        )
        user_b = UserModel(
            user_id=40, bot_id="bot_b", first_seen=now, last_active=now,
        )
        await user_repo.create_user(user_a)
        await user_repo.create_user(user_b)

        log_a = AuditLogModel(
            user_id=40, bot_id="bot_a", event_type="test_event",
            timestamp=now, event_data={"key": "a"},
        )
        log_b = AuditLogModel(
            user_id=40, bot_id="bot_b", event_type="test_event",
            timestamp=now, event_data={"key": "b"},
        )
        await audit_repo.log_event(log_a)
        await audit_repo.log_event(log_b)

        logs_a = await audit_repo.get_user_audit_log(40, bot_id="bot_a")
        logs_b = await audit_repo.get_user_audit_log(40, bot_id="bot_b")

        assert len(logs_a) == 1, "Bot A should see only its audit log"
        assert len(logs_b) == 1, "Bot B should see only its audit log"
        assert logs_a[0].event_data["key"] == "a"
        assert logs_b[0].event_data["key"] == "b"


class TestBackwardCompatibility:
    """Per D-14, D-16: single-bot code works unchanged with default bot_id."""

    async def test_default_bot_id_works(self, user_repo, session_repo, message_repo):
        now = datetime.now(UTC)
        user = UserModel(
            user_id=50, telegram_username="classic",
            first_seen=now, last_active=now,
        )
        await user_repo.create_user(user)

        session = SessionModel(
            session_id="classic_session", user_id=50,
            project_path="/classic", created_at=now, last_used=now,
        )
        await session_repo.create_session(session)

        msg = MessageModel(
            session_id="classic_session", user_id=50,
            timestamp=now, prompt="classic prompt",
        )
        await message_repo.save_message(msg)

        # All queries with default bot_id should work
        fetched_user = await user_repo.get_user(50)
        assert fetched_user is not None
        assert fetched_user.bot_id == "default"

        fetched_session = await session_repo.get_session("classic_session")
        assert fetched_session is not None
        assert fetched_session.bot_id == "default"

        msgs = await message_repo.get_session_messages("classic_session")
        assert len(msgs) == 1
        assert msgs[0].bot_id == "default"

    async def test_get_allowed_users_default_only(self, user_repo):
        now = datetime.now(UTC)
        user_default = UserModel(
            user_id=60, telegram_username="allowed_default",
            first_seen=now, last_active=now, is_allowed=True,
        )
        user_bot_a = UserModel(
            user_id=61, bot_id="bot_a", telegram_username="allowed_a",
            first_seen=now, last_active=now, is_allowed=True,
        )
        await user_repo.create_user(user_default)
        await user_repo.create_user(user_bot_a)

        allowed_default = await user_repo.get_allowed_users()
        allowed_bot_a = await user_repo.get_allowed_users(bot_id="bot_a")

        assert 60 in allowed_default, "Default bot should see its allowed users"
        assert 61 not in allowed_default, "Default bot should NOT see bot_a's users"
        assert 61 in allowed_bot_a, "Bot A should see its own allowed users"


class TestSessionIdCollisionBetweenBots:
    """Per D-10: session IDs from Claude SDK can collide between bots."""

    async def test_same_session_id_different_bots(self, session_repo):
        now = datetime.now(UTC)
        collision_id = "sdk_collided_id"

        sess_a = SessionModel(
            session_id=collision_id, bot_id="bot_a", user_id=70,
            project_path="/p1", created_at=now, last_used=now,
        )
        sess_b = SessionModel(
            session_id=collision_id, bot_id="bot_b", user_id=70,
            project_path="/p1", created_at=now, last_used=now,
        )
        await session_repo.create_session(sess_a)
        await session_repo.create_session(sess_b)

        fetched_a = await session_repo.get_session(collision_id, bot_id="bot_a")
        fetched_b = await session_repo.get_session(collision_id, bot_id="bot_b")

        assert fetched_a is not None
        assert fetched_b is not None
        assert fetched_a.bot_id == "bot_a", "Must return bot_a's session"
        assert fetched_b.bot_id == "bot_b", "Must return bot_b's session"
        assert fetched_a.session_id == fetched_b.session_id == collision_id


class TestCompositeIndexQueries:
    """Verify composite indexes work correctly with multi-bot data."""

    async def test_bulk_sessions_across_bots(self, session_repo, user_repo):
        now = datetime.now(UTC)
        bots = ["bot_a", "bot_b", "bot_c"]
        created = {b: [] for b in bots}

        for i in range(20):
            for bot in bots:
                uid = 100 + i
                user = UserModel(
                    user_id=uid, bot_id=bot,
                    first_seen=now, last_active=now,
                )
                await user_repo.create_user(user)

                session = SessionModel(
                    session_id=f"s_{bot}_{i}", bot_id=bot, user_id=uid,
                    project_path=f"/project_{i}", created_at=now, last_used=now,
                )
                await session_repo.create_session(session)
                created[bot].append(session.session_id)

        # Each bot sees exactly 20 sessions
        for bot in bots:
            sessions = await session_repo.get_user_sessions(
                100 + 5, active_only=True, bot_id=bot
            )
            assert len(sessions) == 1, \
                f"Each user should have 1 session per bot, got {len(sessions)} for {bot}"

    async def test_analytics_isolated_by_bot(self, analytics_repo, user_repo, session_repo, message_repo):
        """Per D-07: analytics queries must include bot_id filter."""
        now = datetime.now(UTC)

        # Create user + session for bot_a
        user_a = UserModel(
            user_id=200, bot_id="bot_a", telegram_username="analytics_a",
            first_seen=now, last_active=now,
        )
        await user_repo.create_user(user_a)
        sess_a = SessionModel(
            session_id="analytics_a", bot_id="bot_a", user_id=200,
            project_path="/p", created_at=now, last_used=now,
        )
        await session_repo.create_session(sess_a)
        msg_a = MessageModel(
            session_id="analytics_a", bot_id="bot_a", user_id=200,
            timestamp=now, prompt="analytics query a",
        )
        await message_repo.save_message(msg_a)

        # Create user + session for bot_b
        user_b = UserModel(
            user_id=200, bot_id="bot_b", telegram_username="analytics_b",
            first_seen=now, last_active=now,
        )
        await user_repo.create_user(user_b)
        sess_b = SessionModel(
            session_id="analytics_b", bot_id="bot_b", user_id=200,
            project_path="/p", created_at=now, last_used=now,
        )
        await session_repo.create_session(sess_b)
        msg_b = MessageModel(
            session_id="analytics_b", bot_id="bot_b", user_id=200,
            timestamp=now, prompt="analytics query b",
        )
        await message_repo.save_message(msg_b)

        stats_a = await analytics_repo.get_user_stats(200, bot_id="bot_a")
        stats_b = await analytics_repo.get_user_stats(200, bot_id="bot_b")

        # Each bot should see its own data
        assert "summary" in stats_a
        assert "summary" in stats_b
        assert stats_a["summary"]["total_messages"] == 1, "Bot A should see 1 message"
        assert stats_b["summary"]["total_messages"] == 1, "Bot B should see 1 message"


class TestSessionManagerCloseSession:
    """Test SessionManager close_session scoped by (session_id, bot_id)."""

    async def test_close_session_own_bot(self, session_manager):
        session = await session_manager.get_or_create_session(
            300, "/close_test", bot_id="bot_a"
        )
        assert session.is_active

        result = await session_manager.close_session(
            session.session_id, bot_id="bot_a"
        )
        assert result is True, "Should close own bot's session"

    async def test_close_session_wrong_bot(self, session_manager):
        session = await session_manager.get_or_create_session(
            301, "/close_test_b", bot_id="bot_a"
        )

        result = await session_manager.close_session(
            session.session_id, bot_id="bot_b"
        )
        assert result is False, "Should not close another bot's session"

    async def test_close_all_user_sessions(self, session_manager):
        await session_manager.get_or_create_session(
            302, "/project_x", bot_id="bot_a"
        )
        await session_manager.get_or_create_session(
            302, "/project_y", bot_id="bot_a"
        )

        closed = await session_manager.close_all_user_sessions(
            302, bot_id="bot_a"
        )
        assert closed == 2, "Should close both sessions for bot_a"

        sessions_after = await session_manager.get_user_sessions(
            302, bot_id="bot_a", active_only=True
        )
        assert len(sessions_after) == 0, "No active sessions should remain for bot_a"

    async def test_close_all_doesnt_affect_other_bot(self, session_manager):
        await session_manager.get_or_create_session(
            303, "/shared_proj", bot_id="bot_a"
        )
        await session_manager.get_or_create_session(
            303, "/shared_proj", bot_id="bot_b"
        )

        closed_a = await session_manager.close_all_user_sessions(
            303, bot_id="bot_a"
        )
        assert closed_a == 1, "Should only close bot_a's session"

        sessions_b = await session_manager.get_user_sessions(
            303, bot_id="bot_b", active_only=True
        )
        assert len(sessions_b) == 1, "Bot B's session should remain active"


class TestToolUsageIsolation:
    """Tool usage records must be scoped by bot_id."""

    async def test_tool_usage_isolated_by_bot(self, tool_repo, session_repo):
        now = datetime.now(UTC)
        sess_a = SessionModel(
            session_id="tool_session", bot_id="bot_a", user_id=500,
            project_path="/p", created_at=now, last_used=now,
        )
        sess_b = SessionModel(
            session_id="tool_session", bot_id="bot_b", user_id=500,
            project_path="/p", created_at=now, last_used=now,
        )
        await session_repo.create_session(sess_a)
        await session_repo.create_session(sess_b)

        tool_a = ToolUsageModel(
            session_id="tool_session", bot_id="bot_a", tool_name="Read",
            timestamp=now, success=True,
        )
        tool_b = ToolUsageModel(
            session_id="tool_session", bot_id="bot_b", tool_name="Bash",
            timestamp=now, success=True,
        )
        await tool_repo.save_tool_usage(tool_a)
        await tool_repo.save_tool_usage(tool_b)

        usage_a = await tool_repo.get_session_tool_usage(
            "tool_session", bot_id="bot_a"
        )
        usage_b = await tool_repo.get_session_tool_usage(
            "tool_session", bot_id="bot_b"
        )

        assert len(usage_a) == 1, "Bot A should only see its tool usage"
        assert len(usage_b) == 1, "Bot B should only see its tool usage"
        assert usage_a[0].tool_name == "Read"
        assert usage_b[0].tool_name == "Bash"
