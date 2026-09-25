from sqlalchemy import func, select

from app.models.models import Title, UserRating


async def rebuild_title_rating(db, title: Title) -> tuple[float, int]:
    """Combine the immutable imported starting point with local reader votes."""
    local_sum, local_count = (await db.execute(
        select(func.coalesce(func.sum(UserRating.score), 0), func.count(UserRating.id))
        .where(UserRating.title_id == title.id)
    )).one()
    seed_count = max(int(title.rating_seed_count or 0), 0)
    seed_score = float(title.rating_seed or 0)
    total_count = seed_count + int(local_count or 0)
    total_score = seed_score * seed_count + float(local_sum or 0)
    title.rating = round(total_score / total_count, 1) if total_count else 0.0
    title.rating_count = total_count
    return title.rating, title.rating_count
