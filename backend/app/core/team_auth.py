"""Resolving {slug} to a team, and deciding who may manage it.

Membership is the whole of the permission model: there is no flag on User to
consult, only the TeamMember rows. Admins pass every check because they are the
ones who create teams in the first place and have to be able to repair them.
"""
from __future__ import annotations

from fastapi import Depends, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import Team, TeamMember, User

TEAM_NOT_FOUND = "Команда не найдена"


async def load_team(db: AsyncSession, slug: str) -> Team:
    """Links come along because every response that carries a team carries them."""
    team = await db.scalar(
        select(Team).where(Team.slug == slug).options(selectinload(Team.links))
    )
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=TEAM_NOT_FOUND)
    return team


async def get_team_by_slug(
    slug: str = Path(...),
    db: AsyncSession = Depends(get_db),
) -> Team:
    return await load_team(db, slug)


async def require_team_member(
    slug: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Team:
    team = await load_team(db, slug)
    if current_user.is_admin:
        return team
    membership = await db.scalar(
        select(TeamMember.id).where(
            TeamMember.team_id == team.id,
            TeamMember.user_id == current_user.id,
        )
    )
    if membership is None:
        # 403 rather than 404: the team page is public, so hiding it here would
        # only confuse a member who mistyped their own slug.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Вы не состоите в этой команде",
        )
    return team
