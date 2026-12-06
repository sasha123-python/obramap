"""Daily platform statistics aggregation (runs once a day in the background worker)."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db as dbmod
from app.models.conversation import Conversation
from app.models.job import Job
from app.models.moderation import AdminAction, Report
from app.models.stats import DailyStat
from app.models.user import Role, User


async def compute_day_stats(db: AsyncSession, target_day: date) -> DailyStat:
    """Compute and upsert metrics for a single UTC calendar day [target_day 00:00, target_day+1 00:00)."""
    start = datetime(target_day.year, target_day.month, target_day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)

    new_clients = (
        await db.scalar(
            select(func.count(User.id)).where(User.role == Role.client, User.created_at >= start, User.created_at < end)
        )
        or 0
    )
    new_contractors = (
        await db.scalar(
            select(func.count(User.id)).where(
                User.role == Role.contractor, User.created_at >= start, User.created_at < end
            )
        )
        or 0
    )
    new_jobs = await db.scalar(select(func.count(Job.id)).where(Job.created_at >= start, Job.created_at < end)) or 0
    new_chats = (
        await db.scalar(
            select(func.count(Conversation.id)).where(Conversation.created_at >= start, Conversation.created_at < end)
        )
        or 0
    )
    new_reports = (
        await db.scalar(select(func.count(Report.id)).where(Report.created_at >= start, Report.created_at < end)) or 0
    )
    new_bans = (
        await db.scalar(
            select(func.count(AdminAction.id)).where(
                AdminAction.action == "ban", AdminAction.created_at >= start, AdminAction.created_at < end
            )
        )
        or 0
    )

    cat_rows = (
        await db.execute(
            select(Job.category, func.count(Job.id))
            .where(Job.created_at >= start, Job.created_at < end)
            .group_by(Job.category)
        )
    ).all()
    categories = {c.value if hasattr(c, "value") else str(c): int(cnt) for c, cnt in cat_rows}

    dist_rows = (
        await db.execute(
            select(Job.district, func.count(Job.id))
            .where(Job.created_at >= start, Job.created_at < end, Job.district.is_not(None), Job.district != "")
            .group_by(Job.district)
        )
    ).all()
    districts = {str(d): int(cnt) for d, cnt in dist_rows}

    now = datetime.now(timezone.utc)
    values = dict(
        day=target_day,
        new_clients=int(new_clients),
        new_contractors=int(new_contractors),
        new_jobs=int(new_jobs),
        new_chats=int(new_chats),
        new_reports=int(new_reports),
        new_bans=int(new_bans),
        categories_json=categories,
        districts_json=districts,
        computed_at=now,
    )
    stmt = (
        pg_insert(DailyStat)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[DailyStat.day],
            set_={k: v for k, v in values.items() if k != "day"},
        )
    )
    await db.execute(stmt)
    await db.commit()
    return await db.get(DailyStat, target_day)


async def compute_missing_stats(db: AsyncSession, lookback_days: int = 90) -> int:
    """Backfill any missing days in the last `lookback_days`, plus refresh yesterday and today."""
    today = datetime.now(timezone.utc).date()
    start_day = today - timedelta(days=lookback_days - 1)
    existing = set((await db.scalars(select(DailyStat.day).where(DailyStat.day >= start_day))).all())
    count = 0
    for i in range(lookback_days):
        d = start_day + timedelta(days=i)
        if d not in existing or d >= today - timedelta(days=1):
            await compute_day_stats(db, d)
            count += 1
    return count


async def run_daily_stats() -> int:
    """Entry point called once per UTC day by the worker loop."""
    async with dbmod.SessionLocal() as db:
        return await compute_missing_stats(db, lookback_days=90)
