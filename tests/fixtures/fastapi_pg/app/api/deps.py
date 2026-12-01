from fastapi import Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token, oauth2_scheme
from app.db.session import get_session
from app.models.user import User


async def get_current_user(token: str = Depends(oauth2_scheme), session: AsyncSession = Depends(get_session)) -> User:
    user_id = decode_token(token)
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401)
    return user
