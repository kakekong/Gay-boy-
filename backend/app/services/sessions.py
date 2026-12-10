"""Ending an account's sessions.

Tokens are signed, not stored, so there is nothing to delete. Instead every
token carries the account's `session_version`, and raising the number makes
every token issued before it worthless on its next use — the 12-hour one
and the 30-day "keep me signed in" one alike (core/deps.py, auth refresh).

Raised when:
- the password is changed (a leaked password stops working everywhere),
- the role changes (no session keeps the old tier's reach),
- the account is deactivated,
- the person presses "Sign out everywhere",
- the director signs the person out.
"""
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record as audit_record
from app.models.user import User


async def end_sessions(db: AsyncSession, user: User, *, actor: User | None, reason: str) -> None:
    before = user.session_version or 0
    user.session_version = before + 1
    await audit_record(db, actor=actor, action="end_sessions", entity="user",
                       entity_id=user.id, before={"session_version": before},
                       after={"session_version": user.session_version, "reason": reason})
