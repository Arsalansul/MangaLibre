from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import UserDocumentAcceptance


CURRENT_DOCUMENT_VERSIONS = {
    "terms": "2026-09-10",
    "privacy": "2026-09-10",
}


async def has_current_document_acceptances(db: AsyncSession, user_id: int) -> bool:
    rows = (await db.execute(
        select(UserDocumentAcceptance.document_type, UserDocumentAcceptance.document_version)
        .where(
            UserDocumentAcceptance.user_id == user_id,
            or_(
                *(
                    (UserDocumentAcceptance.document_type == document_type)
                    & (UserDocumentAcceptance.document_version == version)
                    for document_type, version in CURRENT_DOCUMENT_VERSIONS.items()
                )
            ),
        )
    )).all()
    return set(rows) == set(CURRENT_DOCUMENT_VERSIONS.items())


async def add_missing_current_acceptances(db: AsyncSession, user_id: int) -> None:
    existing = set((await db.execute(
        select(UserDocumentAcceptance.document_type, UserDocumentAcceptance.document_version)
        .where(UserDocumentAcceptance.user_id == user_id)
    )).all())
    for document_type, version in CURRENT_DOCUMENT_VERSIONS.items():
        if (document_type, version) not in existing:
            db.add(UserDocumentAcceptance(
                user_id=user_id,
                document_type=document_type,
                document_version=version,
            ))
