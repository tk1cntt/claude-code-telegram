"""Session management with multi-tenant bot isolation.

Features:
- Session resolution scoped by (bot_id, user_id, project_path)
- Session ID collision handling between bots
- No auto-injection of bot_id — caller is responsible
"""

from datetime import UTC, datetime
from typing import List, Optional
from uuid import uuid4

import structlog

from .models import SessionModel, UserModel
from .repositories import SessionRepository, UserRepository

logger = structlog.get_logger()


class SessionManager:
    """Manage sessions with bot_id-aware resolution.

    Per D-08: Session scoped by (bot_id, user_id, project_path).
    Per D-10: Session IDs from Claude SDK can collide between bots —
              always filter by bot_id.
    Per D-05: bot_id is optional param, not auto-injected from context.
    """

    def __init__(
        self,
        session_repo: SessionRepository,
        user_repo: UserRepository,
    ):
        """Initialize session manager.

        Args:
            session_repo: SessionRepository for session data access.
            user_repo: UserRepository for user data access.
        """
        self._session_repo = session_repo
        self._user_repo = user_repo

    async def get_or_create_session(
        self,
        user_id: int,
        project_path: str,
        session_id: Optional[str] = None,
        bot_id: str = "default",
    ) -> SessionModel:
        """Get existing session or create a new one.

        Resolution order:
        1. If session_id provided, look it up scoped by bot_id (per D-10).
        2. Check for existing active session for this (bot_id, user_id, project_path).
        3. Create new session if none found.

        Per D-09: User record also distinguished by bot_id.
        """
        # Step 1: Look up by explicit session_id, scoped by bot_id
        if session_id:
            existing = await self._session_repo.get_session(
                session_id, bot_id=bot_id
            )
            if existing:
                return existing

        # Step 2: Check for active session for this (bot_id, user_id, project_path)
        sessions = await self._session_repo.get_user_sessions(
            user_id, active_only=True, bot_id=bot_id
        )
        for s in sessions:
            if s.project_path == project_path:
                return s

        # Step 3: Ensure user exists for this bot_id (per D-09)
        user = await self._user_repo.get_user(user_id, bot_id=bot_id)
        if not user:
            user = UserModel(
                user_id=user_id,
                bot_id=bot_id,
                first_seen=datetime.now(UTC),
                last_active=datetime.now(UTC),
            )
            user = await self._user_repo.create_user(user)

        # Step 4: Create new session with bot_id
        session = SessionModel(
            session_id=session_id or str(uuid4()),
            bot_id=bot_id,
            user_id=user_id,
            project_path=project_path,
            created_at=datetime.now(UTC),
            last_used=datetime.now(UTC),
        )
        session = await self._session_repo.create_session(session)

        # Update user session count
        user.session_count += 1
        await self._user_repo.update_user(user)

        logger.info(
            "Created session",
            session_id=session.session_id,
            bot_id=bot_id,
            user_id=user_id,
            project_path=project_path,
        )
        return session

    async def close_session(self, session_id: str, bot_id: str = "default") -> bool:
        """Deactivate a session scoped by (session_id, bot_id).

        Returns True if session was found and deactivated, False otherwise.
        """
        session = await self._session_repo.get_session(session_id, bot_id=bot_id)
        if not session:
            return False

        session.is_active = False
        await self._session_repo.update_session(session)

        logger.info(
            "Closed session",
            session_id=session_id,
            bot_id=bot_id,
        )
        return True

    async def get_user_sessions(
        self,
        user_id: int,
        bot_id: str = "default",
        active_only: bool = True,
    ) -> List[SessionModel]:
        """List sessions for a user scoped by bot_id.

        Per D-08: Same user, different bot → different sessions.
        """
        return await self._session_repo.get_user_sessions(
            user_id, active_only=active_only, bot_id=bot_id
        )

    async def close_all_user_sessions(
        self, user_id: int, bot_id: str = "default"
    ) -> int:
        """Close all active sessions for a user on a specific bot.

        Returns count of sessions closed.
        """
        sessions = await self._session_repo.get_user_sessions(
            user_id, active_only=True, bot_id=bot_id
        )
        closed = 0
        for s in sessions:
            s.is_active = False
            await self._session_repo.update_session(s)
            closed += 1

        if closed:
            logger.info(
                "Closed all user sessions",
                user_id=user_id,
                bot_id=bot_id,
                count=closed,
            )
        return closed
