"""Common API dependencies."""

import logging
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.utils.security import decode_access_token

logger = logging.getLogger(__name__)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


async def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Get current user from JWT token (SSO via test.hensler.work).

    Auto-creates user on first access if valid token but user doesn't exist.
    Preserves username-based file isolation.
    """
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated"
        )

    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token"
        )

    # Extract user identifiers (supports both token formats)
    username = payload.get("username")
    is_admin = payload.get("is_admin", False)

    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload"
        )

    # Find user by username (not ID, as IDs differ between systems)
    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()

    # AUTO-CREATE user if valid SSO token but user doesn't exist
    if user is None:
        user = User(
            username=username,
            email=f"{username}@test.hensler.work",  # Placeholder email
            hashed_password="",  # Empty - SSO users don't need passwords
            is_active=True,
            is_admin=is_admin,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)

        # Log SSO user creation
        logger.info(f"Auto-created SSO user: {username} (admin={is_admin})")

    # Sync admin status if changed in external system
    elif user.is_admin != is_admin and user.hashed_password == "":
        # Only update if SSO user (identified by empty password)
        user.is_admin = is_admin
        await db.commit()

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User inactive"
        )

    return user
