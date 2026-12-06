"""Reviews after completion; contractor rating is recomputed from all reviews (never drifts)."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import get_current_user
from app.models.contractor_profile import ContractorProfile
from app.models.job import Job, JobStatus
from app.models.quote import Quote, QuoteStatus
from app.models.review import Review
from app.models.user import User
from app.schemas.review import ReviewIn, ReviewOut

router = APIRouter(tags=["reviews"])


def review_out(r: Review) -> ReviewOut:
    return ReviewOut(
        id=r.id,
        job_id=r.job_id,
        job_title=r.job.title,
        contractor_id=r.contractor_id,
        client_name=r.client.name.split(" ")[0],
        rating=r.rating,
        comment=r.comment,
        created_at=r.created_at,
    )


async def recompute_rating(db: AsyncSession, contractor_id: int) -> None:
    avg, cnt = (
        await db.execute(
            select(func.coalesce(func.avg(Review.rating), 0), func.count(Review.id)).where(
                Review.contractor_id == contractor_id
            )
        )
    ).one()
    await db.execute(
        update(ContractorProfile)
        .where(ContractorProfile.user_id == contractor_id)
        .values(rating_avg=float(avg), rating_count=cnt)
    )


@router.post("/jobs/{job_id}/review", response_model=ReviewOut, status_code=201)
async def create_review(
    job_id: int, data: ReviewIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    job = await db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
    if job.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el cliente de la obra puede valorarla")
    if job.status != JobStatus.completed:
        raise HTTPException(status.HTTP_409_CONFLICT, "Podrás valorar cuando la obra esté completada")
    q = await db.scalar(select(Quote).where(Quote.job_id == job.id, Quote.status == QuoteStatus.accepted))
    if not q:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta obra no tiene un profesional contratado")
    r = Review(
        job_id=job.id, client_id=user.id, contractor_id=q.contractor_id, rating=data.rating, comment=data.comment
    )
    db.add(r)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya valoraste esta obra")
    await recompute_rating(db, q.contractor_id)
    await db.commit()
    return review_out(await db.get(Review, r.id))


@router.get("/contractors/{contractor_id}/reviews", response_model=list[ReviewOut])
async def contractor_reviews(
    contractor_id: int, db: AsyncSession = Depends(get_db), limit: int = Query(50, ge=1, le=200)
):
    rows = await db.scalars(
        select(Review).where(Review.contractor_id == contractor_id).order_by(Review.created_at.desc()).limit(limit)
    )
    return [review_out(r) for r in rows]


@router.get("/reviews/mine", response_model=list[ReviewOut])
async def my_reviews(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(
        select(Review)
        .where((Review.client_id == user.id) | (Review.contractor_id == user.id))
        .order_by(Review.created_at.desc())
    )
    return [review_out(r) for r in rows]
