from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class DailyStat(Base):
    """Pre-aggregated daily platform statistics computed once a day by the worker."""

    __tablename__ = "daily_stats"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    new_clients: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    new_contractors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    new_jobs: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    new_chats: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    new_reports: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    new_bans: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    categories_json: Mapped[dict] = mapped_column(JSON, default=dict)
    districts_json: Mapped[dict] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
