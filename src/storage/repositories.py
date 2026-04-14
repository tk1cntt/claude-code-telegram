"""Data access layer using repository pattern.

Features:
- Clean data access API
- Query optimization
- Error handling
"""

import json
from datetime import UTC, datetime
from typing import Dict, List, Optional

import structlog

from .database import DatabaseManager
from .models import (
    AuditLogModel,
    CostTrackingModel,
    MessageModel,
    ProjectThreadModel,
    SessionModel,
    TaskQueueItemModel,
    TaskStatusHistoryModel,
    ToolUsageModel,
    UserModel,
)

logger = structlog.get_logger()


class UserRepository:
    """User data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def get_user(self, user_id: int, bot_id: str = "default") -> Optional[UserModel]:
        """Get user by ID."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM users WHERE user_id = ? AND bot_id = ?", (user_id, bot_id)
            )
            row = await cursor.fetchone()
            return UserModel.from_row(row) if row else None

    async def create_user(self, user: UserModel) -> UserModel:
        """Create new user."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO users
                (user_id, bot_id, telegram_username, first_seen,
                 last_active, is_allowed)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (
                    user.user_id,
                    user.bot_id,
                    user.telegram_username,
                    user.first_seen or datetime.now(UTC),
                    user.last_active or datetime.now(UTC),
                    user.is_allowed,
                ),
            )
            await conn.commit()

            logger.info(
                "Created user", user_id=user.user_id, username=user.telegram_username
            )
            return user

    async def update_user(self, user: UserModel):
        """Update user data."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                UPDATE users
                SET telegram_username = ?, last_active = ?,
                    total_cost = ?, message_count = ?, session_count = ?
                WHERE user_id = ? AND bot_id = ?
            """,
                (
                    user.telegram_username,
                    user.last_active or datetime.now(UTC),
                    user.total_cost,
                    user.message_count,
                    user.session_count,
                    user.user_id,
                    user.bot_id,
                ),
            )
            await conn.commit()

    async def get_allowed_users(self, bot_id: str = "default") -> List[int]:
        """Get list of allowed user IDs."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT user_id FROM users WHERE is_allowed = TRUE AND bot_id = ?",
                (bot_id,),
            )
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

    async def set_user_allowed(self, user_id: int, allowed: bool, bot_id: str = "default"):
        """Set user allowed status."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                "UPDATE users SET is_allowed = ? WHERE user_id = ? AND bot_id = ?",
                (allowed, user_id, bot_id),
            )
            await conn.commit()

            logger.info("Updated user permissions", user_id=user_id, allowed=allowed)

    async def get_all_users(self, bot_id: str = "default") -> List[UserModel]:
        """Get all users."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM users WHERE bot_id = ? ORDER BY first_seen DESC",
                (bot_id,),
            )
            rows = await cursor.fetchall()
            return [UserModel.from_row(row) for row in rows]


class SessionRepository:
    """Session data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def get_session(self, session_id: str, bot_id: str = "default") -> Optional[SessionModel]:
        """Get session by ID."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM sessions WHERE session_id = ? AND bot_id = ?",
                (session_id, bot_id),
            )
            row = await cursor.fetchone()
            return SessionModel.from_row(row) if row else None

    async def create_session(self, session: SessionModel) -> SessionModel:
        """Create new session."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO sessions
                (session_id, bot_id, user_id, project_path, created_at, last_used)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (
                    session.session_id,
                    session.bot_id,
                    session.user_id,
                    session.project_path,
                    session.created_at,
                    session.last_used,
                ),
            )
            await conn.commit()

            logger.info(
                "Created session",
                session_id=session.session_id,
                user_id=session.user_id,
            )
            return session

    async def update_session(self, session: SessionModel):
        """Update session data."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                UPDATE sessions
                SET last_used = ?, total_cost = ?, total_turns = ?,
                    message_count = ?, is_active = ?
                WHERE session_id = ? AND bot_id = ?
            """,
                (
                    session.last_used,
                    session.total_cost,
                    session.total_turns,
                    session.message_count,
                    session.is_active,
                    session.session_id,
                    session.bot_id,
                ),
            )
            await conn.commit()

    async def get_user_sessions(
        self, user_id: int, active_only: bool = True, bot_id: str = "default"
    ) -> List[SessionModel]:
        """Get sessions for user."""
        async with self.db.get_connection() as conn:
            query = "SELECT * FROM sessions WHERE user_id = ? AND bot_id = ?"
            params: list = [user_id, bot_id]

            if active_only:
                query += " AND is_active = TRUE"

            query += " ORDER BY last_used DESC"

            cursor = await conn.execute(query, params)
            rows = await cursor.fetchall()
            return [SessionModel.from_row(row) for row in rows]

    async def cleanup_old_sessions(self, days: int = 30, bot_id: str = "default") -> int:
        """Mark old sessions as inactive."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE sessions
                SET is_active = FALSE
                WHERE last_used < datetime('now', '-' || ? || ' days')
                  AND is_active = TRUE
                  AND bot_id = ?
            """,
                (days, bot_id),
            )
            await conn.commit()

            affected = cursor.rowcount
            logger.info("Cleaned up old sessions", count=affected, days=days)
            return affected

    async def get_sessions_by_project(self, project_path: str, bot_id: str = "default") -> List[SessionModel]:
        """Get sessions for a specific project."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM sessions
                WHERE project_path = ? AND is_active = TRUE AND bot_id = ?
                ORDER BY last_used DESC
            """,
                (project_path, bot_id),
            )
            rows = await cursor.fetchall()
            return [SessionModel.from_row(row) for row in rows]


class ProjectThreadRepository:
    """Project-thread mapping data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def get_by_chat_thread(
        self, chat_id: int, message_thread_id: int
    ) -> Optional[ProjectThreadModel]:
        """Find active mapping by chat+thread."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM project_threads
                WHERE chat_id = ? AND message_thread_id = ? AND is_active = TRUE
            """,
                (chat_id, message_thread_id),
            )
            row = await cursor.fetchone()
            return ProjectThreadModel.from_row(row) if row else None

    async def get_by_chat_project(
        self, chat_id: int, project_slug: str
    ) -> Optional[ProjectThreadModel]:
        """Find mapping by chat+project slug."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM project_threads
                WHERE chat_id = ? AND project_slug = ?
            """,
                (chat_id, project_slug),
            )
            row = await cursor.fetchone()
            return ProjectThreadModel.from_row(row) if row else None

    async def upsert_mapping(
        self,
        project_slug: str,
        chat_id: int,
        message_thread_id: int,
        topic_name: str,
        is_active: bool = True,
    ) -> ProjectThreadModel:
        """Create or update mapping by unique chat+project key."""
        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO project_threads (
                    project_slug, chat_id, message_thread_id, topic_name, is_active
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, project_slug) DO UPDATE SET
                    message_thread_id = excluded.message_thread_id,
                    topic_name = excluded.topic_name,
                    is_active = excluded.is_active,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (project_slug, chat_id, message_thread_id, topic_name, is_active),
            )
            await conn.commit()

        mapping = await self.get_by_chat_project(
            chat_id=chat_id, project_slug=project_slug
        )
        if not mapping:
            raise RuntimeError("Failed to upsert project thread mapping")
        return mapping

    async def deactivate_missing_projects(
        self, chat_id: int, active_project_slugs: List[str]
    ) -> int:
        """Deactivate mappings for projects no longer enabled/present."""
        async with self.db.get_connection() as conn:
            if active_project_slugs:
                placeholders = ",".join("?" for _ in active_project_slugs)
                query = f"""
                    UPDATE project_threads
                    SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
                    WHERE chat_id = ?
                      AND project_slug NOT IN ({placeholders})
                      AND is_active = TRUE
                """
                params = [chat_id] + active_project_slugs
                cursor = await conn.execute(query, params)
            else:
                cursor = await conn.execute(
                    """
                    UPDATE project_threads
                    SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
                    WHERE chat_id = ? AND is_active = TRUE
                """,
                    (chat_id,),
                )
            await conn.commit()
            return cursor.rowcount

    async def list_stale_active_mappings(
        self, chat_id: int, active_project_slugs: List[str]
    ) -> List[ProjectThreadModel]:
        """List active mappings that are no longer enabled/present."""
        async with self.db.get_connection() as conn:
            if active_project_slugs:
                placeholders = ",".join("?" for _ in active_project_slugs)
                query = f"""
                    SELECT * FROM project_threads
                    WHERE chat_id = ?
                      AND is_active = TRUE
                      AND project_slug NOT IN ({placeholders})
                    ORDER BY project_slug ASC
                """
                params = [chat_id] + active_project_slugs
                cursor = await conn.execute(query, params)
            else:
                cursor = await conn.execute(
                    """
                    SELECT * FROM project_threads
                    WHERE chat_id = ? AND is_active = TRUE
                    ORDER BY project_slug ASC
                """,
                    (chat_id,),
                )
            rows = await cursor.fetchall()
            return [ProjectThreadModel.from_row(row) for row in rows]

    async def set_active(self, chat_id: int, project_slug: str, is_active: bool) -> int:
        """Set active flag for a mapping by chat+project."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE project_threads
                SET is_active = ?, updated_at = CURRENT_TIMESTAMP
                WHERE chat_id = ? AND project_slug = ?
            """,
                (is_active, chat_id, project_slug),
            )
            await conn.commit()
            return cursor.rowcount

    async def list_by_chat(
        self, chat_id: int, active_only: bool = True
    ) -> List[ProjectThreadModel]:
        """List mappings for a chat."""
        async with self.db.get_connection() as conn:
            query = "SELECT * FROM project_threads WHERE chat_id = ?"
            params = [chat_id]
            if active_only:
                query += " AND is_active = TRUE"
            query += " ORDER BY project_slug ASC"
            cursor = await conn.execute(query, params)
            rows = await cursor.fetchall()
            return [ProjectThreadModel.from_row(row) for row in rows]


class MessageRepository:
    """Message data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def save_message(self, message: MessageModel) -> int:
        """Save message and return ID."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO messages
                (session_id, bot_id, user_id, timestamp, prompt,
                 response, cost, duration_ms, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    message.session_id,
                    message.bot_id,
                    message.user_id,
                    message.timestamp,
                    message.prompt,
                    message.response,
                    message.cost,
                    message.duration_ms,
                    message.error,
                ),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_session_messages(
        self, session_id: str, limit: int = 50, bot_id: str = "default"
    ) -> List[MessageModel]:
        """Get messages for session."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM messages
                WHERE session_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            """,
                (session_id, bot_id, limit),
            )
            rows = await cursor.fetchall()
            return [MessageModel.from_row(row) for row in rows]

    async def get_user_messages(
        self, user_id: int, limit: int = 100, bot_id: str = "default"
    ) -> List[MessageModel]:
        """Get messages for user."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM messages
                WHERE user_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            """,
                (user_id, bot_id, limit),
            )
            rows = await cursor.fetchall()
            return [MessageModel.from_row(row) for row in rows]

    async def get_recent_messages(self, hours: int = 24, bot_id: str = "default") -> List[MessageModel]:
        """Get recent messages."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM messages
                WHERE timestamp > datetime('now', '-' || ? || ' hours')
                  AND bot_id = ?
                ORDER BY timestamp DESC
            """,
                (hours, bot_id),
            )
            rows = await cursor.fetchall()
            return [MessageModel.from_row(row) for row in rows]


class ToolUsageRepository:
    """Tool usage data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def save_tool_usage(self, tool_usage: ToolUsageModel) -> int:
        """Save tool usage and return ID."""
        async with self.db.get_connection() as conn:
            tool_input_json = (
                json.dumps(tool_usage.tool_input) if tool_usage.tool_input else None
            )

            cursor = await conn.execute(
                """
                INSERT INTO tool_usage
                (session_id, bot_id, message_id, tool_name, tool_input,
                 timestamp, success, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    tool_usage.session_id,
                    tool_usage.bot_id,
                    tool_usage.message_id,
                    tool_usage.tool_name,
                    tool_input_json,
                    tool_usage.timestamp,
                    tool_usage.success,
                    tool_usage.error_message,
                ),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_session_tool_usage(self, session_id: str, bot_id: str = "default") -> List[ToolUsageModel]:
        """Get tool usage for session."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM tool_usage
                WHERE session_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
            """,
                (session_id, bot_id),
            )
            rows = await cursor.fetchall()
            return [ToolUsageModel.from_row(row) for row in rows]

    async def get_user_tool_usage(self, user_id: int, bot_id: str = "default") -> List[ToolUsageModel]:
        """Get tool usage for user."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT tu.* FROM tool_usage tu
                JOIN sessions s ON tu.session_id = s.session_id
                WHERE s.user_id = ? AND s.bot_id = ? AND tu.bot_id = ?
                ORDER BY tu.timestamp DESC
            """,
                (user_id, bot_id, bot_id),
            )
            rows = await cursor.fetchall()
            return [ToolUsageModel.from_row(row) for row in rows]

    async def get_tool_stats(self, bot_id: str = "default") -> List[Dict[str, any]]:
        """Get tool usage statistics."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT
                    tool_name,
                    COUNT(*) as usage_count,
                    COUNT(DISTINCT session_id) as sessions_used,
                    SUM(CASE WHEN success = TRUE THEN 1 ELSE 0 END) as success_count,
                    SUM(CASE WHEN success = FALSE THEN 1 ELSE 0 END) as error_count
                FROM tool_usage
                WHERE bot_id = ?
                GROUP BY tool_name
                ORDER BY usage_count DESC
            """,
                (bot_id,),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]


class AuditLogRepository:
    """Audit log data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def log_event(self, audit_log: AuditLogModel) -> int:
        """Log audit event and return ID."""
        async with self.db.get_connection() as conn:
            event_data_json = (
                json.dumps(audit_log.event_data) if audit_log.event_data else None
            )

            cursor = await conn.execute(
                """
                INSERT INTO audit_log
                (user_id, bot_id, event_type, event_data, success, timestamp, ip_address)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    audit_log.user_id,
                    audit_log.bot_id,
                    audit_log.event_type,
                    event_data_json,
                    audit_log.success,
                    audit_log.timestamp,
                    audit_log.ip_address,
                ),
            )
            await conn.commit()
            return cursor.lastrowid

    async def get_user_audit_log(
        self, user_id: int, limit: int = 100, bot_id: str = "default"
    ) -> List[AuditLogModel]:
        """Get audit log for user."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM audit_log
                WHERE user_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            """,
                (user_id, bot_id, limit),
            )
            rows = await cursor.fetchall()
            return [AuditLogModel.from_row(row) for row in rows]

    async def get_recent_audit_log(self, hours: int = 24, bot_id: str = "default") -> List[AuditLogModel]:
        """Get recent audit log entries."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM audit_log
                WHERE timestamp > datetime('now', '-' || ? || ' hours')
                  AND bot_id = ?
                ORDER BY timestamp DESC
            """,
                (hours, bot_id),
            )
            rows = await cursor.fetchall()
            return [AuditLogModel.from_row(row) for row in rows]


class CostTrackingRepository:
    """Cost tracking data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def update_daily_cost(
        self, user_id: int, cost: float, date: str = None, bot_id: str = "default"
    ):
        """Update daily cost for user."""
        if not date:
            date = datetime.now(UTC).strftime("%Y-%m-%d")

        async with self.db.get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO cost_tracking (user_id, bot_id, date, daily_cost, request_count)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(user_id, bot_id, date)
                DO UPDATE SET
                    daily_cost = daily_cost + ?,
                    request_count = request_count + 1
            """,
                (user_id, bot_id, date, cost, cost),
            )
            await conn.commit()

    async def get_user_daily_costs(
        self, user_id: int, days: int = 30, bot_id: str = "default"
    ) -> List[CostTrackingModel]:
        """Get user's daily costs."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM cost_tracking
                WHERE user_id = ? AND bot_id = ? AND date >= date('now', '-' || ? || ' days')
                ORDER BY date DESC
            """,
                (user_id, bot_id, days),
            )
            rows = await cursor.fetchall()
            return [CostTrackingModel.from_row(row) for row in rows]

    async def get_total_costs(self, days: int = 30, bot_id: str = "default") -> List[Dict[str, any]]:
        """Get total costs by day."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT
                    date,
                    SUM(daily_cost) as total_cost,
                    SUM(request_count) as total_requests,
                    COUNT(DISTINCT user_id) as active_users
                FROM cost_tracking
                WHERE date >= date('now', '-' || ? || ' days') AND bot_id = ?
                GROUP BY date
                ORDER BY date DESC
            """,
                (days, bot_id),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]


class AnalyticsRepository:
    """Analytics and reporting."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def get_user_stats(self, user_id: int, bot_id: str = "default") -> Dict[str, any]:
        """Get user statistics."""
        async with self.db.get_connection() as conn:
            # User summary
            cursor = await conn.execute(
                """
                SELECT
                    COUNT(DISTINCT session_id) as total_sessions,
                    COUNT(*) as total_messages,
                    SUM(cost) as total_cost,
                    AVG(cost) as avg_cost,
                    MAX(timestamp) as last_activity,
                    AVG(duration_ms) as avg_duration
                FROM messages
                WHERE user_id = ? AND bot_id = ?
            """,
                (user_id, bot_id),
            )

            summary = dict(await cursor.fetchone())

            # Daily usage (last 30 days)
            cursor = await conn.execute(
                """
                SELECT
                    date(timestamp) as date,
                    COUNT(*) as messages,
                    SUM(cost) as cost,
                    COUNT(DISTINCT session_id) as sessions
                FROM messages
                WHERE user_id = ? AND bot_id = ? AND timestamp >= datetime('now', '-30 days')
                GROUP BY date(timestamp)
                ORDER BY date DESC
            """,
                (user_id, bot_id),
            )

            daily_usage = [dict(row) for row in await cursor.fetchall()]

            # Most used tools
            cursor = await conn.execute(
                """
                SELECT
                    tu.tool_name,
                    COUNT(*) as usage_count
                FROM tool_usage tu
                JOIN sessions s ON tu.session_id = s.session_id
                WHERE s.user_id = ? AND s.bot_id = ? AND tu.bot_id = ?
                GROUP BY tu.tool_name
                ORDER BY usage_count DESC
                LIMIT 10
            """,
                (user_id, bot_id, bot_id),
            )

            top_tools = [dict(row) for row in await cursor.fetchall()]

            return {
                "summary": summary,
                "daily_usage": daily_usage,
                "top_tools": top_tools,
            }

    async def get_system_stats(self, bot_id: str = "default") -> Dict[str, any]:
        """Get system-wide statistics."""
        async with self.db.get_connection() as conn:
            # Overall stats
            cursor = await conn.execute(
                """
                SELECT
                    COUNT(DISTINCT user_id) as total_users,
                    COUNT(DISTINCT session_id) as total_sessions,
                    COUNT(*) as total_messages,
                    SUM(cost) as total_cost,
                    AVG(duration_ms) as avg_duration
                FROM messages
                WHERE bot_id = ?
                """,
                (bot_id,),
            )

            overall = dict(await cursor.fetchone())

            # Active users (last 7 days)
            cursor = await conn.execute(
                """
                SELECT COUNT(DISTINCT user_id) as active_users
                FROM messages
                WHERE timestamp > datetime('now', '-7 days') AND bot_id = ?
                """,
                (bot_id,),
            )

            active_users = (await cursor.fetchone())[0]
            overall["active_users_7d"] = active_users

            # Top users by cost
            cursor = await conn.execute(
                """
                SELECT
                    u.user_id,
                    u.telegram_username,
                    SUM(m.cost) as total_cost,
                    COUNT(m.message_id) as total_messages
                FROM messages m
                JOIN users u ON m.user_id = u.user_id
                WHERE m.bot_id = ? AND u.bot_id = ?
                GROUP BY u.user_id
                ORDER BY total_cost DESC
                LIMIT 10
                """,
                (bot_id, bot_id),
            )

            top_users = [dict(row) for row in await cursor.fetchall()]

            # Tool usage stats
            cursor = await conn.execute(
                """
                SELECT
                    tool_name,
                    COUNT(*) as usage_count,
                    COUNT(DISTINCT session_id) as sessions_used
                FROM tool_usage
                WHERE bot_id = ?
                GROUP BY tool_name
                ORDER BY usage_count DESC
                LIMIT 10
                """,
                (bot_id,),
            )

            tool_stats = [dict(row) for row in await cursor.fetchall()]

            # Daily activity (last 30 days)
            cursor = await conn.execute(
                """
                SELECT
                    date(timestamp) as date,
                    COUNT(DISTINCT user_id) as active_users,
                    COUNT(*) as total_messages,
                    SUM(cost) as total_cost
                FROM messages
                WHERE timestamp >= datetime('now', '-30 days') AND bot_id = ?
                GROUP BY date(timestamp)
                ORDER BY date DESC
                """,
                (bot_id,),
            )

            daily_activity = [dict(row) for row in await cursor.fetchall()]

            return {
                "overall": overall,
                "top_users": top_users,
                "tool_stats": tool_stats,
                "daily_activity": daily_activity,
            }

    async def get_session_count(self, bot_id: str = "default") -> int:
        """Get total session count for a bot."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE bot_id = ?",
                (bot_id,),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_session_count_per_bot(self) -> Dict[str, int]:
        """Get session count grouped by bot_id."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT bot_id, COUNT(*) as cnt FROM sessions GROUP BY bot_id"
            )
            rows = await cursor.fetchall()
            return {row[0]: row[1] for row in rows}


class TaskQueueRepository:
    """Task queue data access with subtask support."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def enqueue(self, task: TaskQueueItemModel) -> str:
        """Insert new task into queue. Returns task id."""
        async with self.db.get_connection() as conn:
            result_json = (
                json.dumps(task.result) if task.result else None
            )
            metadata_json = (
                json.dumps(task.metadata) if task.metadata else None
            )

            await conn.execute(
                """
                INSERT INTO task_queue_items (
                    id, bot_id, parent_task_id, subtask_order, task_type,
                    description, skill_required, priority, status,
                    worker_bot_id, callback_chat_id, timeout_seconds,
                    max_retries, retry_count, source, jira_issue_key,
                    jira_synced, session_id, result, metadata, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.id,
                    task.bot_id,
                    task.parent_task_id,
                    task.subtask_order,
                    task.task_type,
                    task.description,
                    task.skill_required,
                    task.priority,
                    task.status,
                    task.worker_bot_id,
                    task.callback_chat_id,
                    task.timeout_seconds,
                    task.max_retries,
                    task.retry_count,
                    task.source,
                    task.jira_issue_key,
                    int(task.jira_synced),
                    task.session_id,
                    result_json,
                    metadata_json,
                    task.created_at or datetime.now(UTC),
                ),
            )
            await conn.commit()

        logger.debug(
            "Task enqueued",
            task_id=task.id,
            task_type=task.task_type,
            skill=task.skill_required,
            priority=task.priority,
        )
        return task.id

    async def dequeue(
        self, worker_skill: str, bot_id: str = "default"
    ) -> Optional[TaskQueueItemModel]:
        """Get highest-priority pending task matching skill."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE status = 'pending' AND bot_id = ?
                  AND (skill_required = ? OR skill_required = 'any')
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
                """,
                (bot_id, worker_skill),
            )
            row = await cursor.fetchone()
            return TaskQueueItemModel.from_row(row) if row else None

    async def dequeue_any(self, bot_id: str = "default") -> Optional[TaskQueueItemModel]:
        """Get highest-priority pending task regardless of skill."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE status = 'pending' AND bot_id = ?
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
                """,
                (bot_id,),
            )
            row = await cursor.fetchone()
            return TaskQueueItemModel.from_row(row) if row else None

    async def mark_dispatched(
        self, task_id: str, worker_id: str, bot_id: str = "default"
    ) -> bool:
        """Mark task as dispatched to worker."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE task_queue_items
                SET status = 'dispatched', worker_bot_id = ?,
                    dispatched_at = ?
                WHERE id = ? AND bot_id = ? AND status = 'pending'
                """,
                (worker_id, datetime.now(UTC), task_id, bot_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def mark_completed(
        self, task_id: str, result: dict, bot_id: str = "default"
    ) -> bool:
        """Mark task as completed with result."""
        result_json = json.dumps(result)
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE task_queue_items
                SET status = 'completed', result = ?, completed_at = ?
                WHERE id = ? AND bot_id = ? AND status = 'dispatched'
                """,
                (result_json, datetime.now(UTC), task_id, bot_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def mark_failed(
        self, task_id: str, bot_id: str = "default"
    ) -> bool:
        """Mark task as failed, increment retry count."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE task_queue_items
                SET status = 'failed', retry_count = retry_count + 1,
                    completed_at = ?
                WHERE id = ? AND bot_id = ? AND status = 'dispatched'
                """,
                (datetime.now(UTC), task_id, bot_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def get_pending_subtasks(
        self, parent_task_id: str, bot_id: str = "default"
    ) -> List[TaskQueueItemModel]:
        """Get pending subtasks for a parent task."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE parent_task_id = ? AND status = 'pending'
                  AND bot_id = ?
                ORDER BY subtask_order ASC
                """,
                (parent_task_id, bot_id),
            )
            rows = await cursor.fetchall()
            return [TaskQueueItemModel.from_row(row) for row in rows]

    async def get_retryable_tasks(
        self, max_retries: int = 3, bot_id: str = "default"
    ) -> List[TaskQueueItemModel]:
        """Get failed tasks that can be retried."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE status = 'failed' AND retry_count < ?
                  AND bot_id = ?
                ORDER BY priority ASC, created_at ASC
                """,
                (max_retries, bot_id),
            )
            rows = await cursor.fetchall()
            return [TaskQueueItemModel.from_row(row) for row in rows]

    async def get_task(
        self, task_id: str, bot_id: str = "default"
    ) -> Optional[TaskQueueItemModel]:
        """Get single task by ID."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM task_queue_items WHERE id = ? AND bot_id = ?",
                (task_id, bot_id),
            )
            row = await cursor.fetchone()
            return TaskQueueItemModel.from_row(row) if row else None

    async def get_active_tasks(
        self, bot_id: str = "default"
    ) -> List[TaskQueueItemModel]:
        """Get all dispatched (in-flight) tasks for recovery."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE status = 'dispatched' AND bot_id = ?
                ORDER BY dispatched_at ASC
                """,
                (bot_id,),
            )
            rows = await cursor.fetchall()
            return [TaskQueueItemModel.from_row(row) for row in rows]

    async def count_pending(self, bot_id: str = "default") -> int:
        """Count pending tasks."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM task_queue_items WHERE status = 'pending' AND bot_id = ?",
                (bot_id,),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def reset_to_pending(
        self, task_id: str, bot_id: str = "default"
    ) -> bool:
        """Reset a dispatched task back to pending (for recovery)."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE task_queue_items
                SET status = 'pending', worker_bot_id = NULL,
                    dispatched_at = NULL
                WHERE id = ? AND bot_id = ? AND status = 'dispatched'
                """,
                (task_id, bot_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def reset_all_dispatched_to_pending(
        self, bot_id: str = "default"
    ) -> int:
        """Reset all dispatched tasks to pending (crash recovery)."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE task_queue_items
                SET status = 'pending', worker_bot_id = NULL,
                    dispatched_at = NULL
                WHERE status = 'dispatched' AND bot_id = ?
                """,
                (bot_id,),
            )
            await conn.commit()
            return cursor.rowcount

    async def mark_jira_synced(
        self, task_id: str, bot_id: str = "default"
    ) -> bool:
        """Mark task as synced with Jira."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                "UPDATE task_queue_items SET jira_synced = 1 WHERE id = ? AND bot_id = ?",
                (task_id, bot_id),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def get_jira_unsynced(
        self, bot_id: str = "default"
    ) -> List[TaskQueueItemModel]:
        """Get tasks with jira_issue_key that haven't been synced."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_queue_items
                WHERE jira_issue_key IS NOT NULL AND jira_synced = 0
                  AND status = 'completed' AND bot_id = ?
                """,
                (bot_id,),
            )
            rows = await cursor.fetchall()
            return [TaskQueueItemModel.from_row(row) for row in rows]


class TaskStatusRepository:
    """Task status history data access."""

    def __init__(self, db_manager: DatabaseManager):
        """Initialize repository."""
        self.db = db_manager

    async def insert(self, status: TaskStatusHistoryModel) -> int:
        """Insert a status history record."""
        async with self.db.get_connection() as conn:
            files_json = (
                json.dumps(status.files_modified) if status.files_modified else None
            )
            cursor = await conn.execute(
                """
                INSERT INTO task_status_history
                (task_id, worker_bot_id, phase, tool_name, files_modified,
                 elapsed_seconds, session_id, timestamp, bot_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    status.task_id,
                    status.worker_bot_id,
                    status.phase,
                    status.tool_name,
                    files_json,
                    status.elapsed_seconds,
                    status.session_id,
                    status.timestamp,
                    status.bot_id,
                ),
            )
            await conn.commit()
            return cursor.lastrowid or 0

    async def get_by_task_id(
        self, task_id: str, limit: int = 50, bot_id: str = "default"
    ) -> List[TaskStatusHistoryModel]:
        """Get status history for a task."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_status_history
                WHERE task_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (task_id, bot_id, limit),
            )
            rows = await cursor.fetchall()
            return [TaskStatusHistoryModel.from_row(row) for row in rows]

    async def get_latest(
        self, task_id: str, bot_id: str = "default"
    ) -> Optional[TaskStatusHistoryModel]:
        """Get the most recent status for a task."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_status_history
                WHERE task_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (task_id, bot_id),
            )
            row = await cursor.fetchone()
            return TaskStatusHistoryModel.from_row(row) if row else None

    async def get_latest_by_session(
        self, session_id: str, bot_id: str = "default"
    ) -> Optional[TaskStatusHistoryModel]:
        """Get the most recent status record for a Claude session ID."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_status_history
                WHERE session_id = ? AND bot_id = ?
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (session_id, bot_id),
            )
            row = await cursor.fetchone()
            return TaskStatusHistoryModel.from_row(row) if row else None

    async def get_active_tasks_status(
        self, bot_id: str = "default"
    ) -> Dict[str, TaskStatusHistoryModel]:
        """Get latest status for each distinct task_id."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT tsh.* FROM task_status_history tsh
                INNER JOIN (
                    SELECT task_id, MAX(timestamp) as max_ts
                    FROM task_status_history
                    WHERE bot_id = ?
                    GROUP BY task_id
                ) latest ON tsh.task_id = latest.task_id AND tsh.timestamp = latest.max_ts
                WHERE tsh.bot_id = ?
                """,
                (bot_id, bot_id),
            )
            rows = await cursor.fetchall()
            return {
                row["task_id"]: TaskStatusHistoryModel.from_row(row)
                for row in rows
            }

    async def cleanup_before(
        self, before_ts: datetime, bot_id: str = "default"
    ) -> int:
        """Delete status records older than the given timestamp."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                DELETE FROM task_status_history
                WHERE timestamp < ? AND bot_id = ?
                """,
                (before_ts.isoformat(), bot_id),
            )
            await conn.commit()
            return cursor.rowcount

    async def get_recent_all(
        self, limit: int = 50, bot_id: str = "default"
    ) -> List[TaskStatusHistoryModel]:
        """Get most recent status entries across all tasks."""
        async with self.db.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT * FROM task_status_history
                WHERE bot_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (bot_id, limit),
            )
            rows = await cursor.fetchall()
            return [TaskStatusHistoryModel.from_row(row) for row in rows]
