"""User-facing abuse/incident reporting from a profile, chat, or job listing → admin queue."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import require_verified
from app.core.security import report_ip_limiter, report_limiter
from app.models.contractor_profile import ContractorProfile
from app.models.conversation import Conversation
from app.models.job import Job
from app.models.moderation import Report
from app.models.user import User
from app.schemas.admin import ReportCreateIn
from app.services import chat

router = APIRouter(prefix="/reports", tags=["reports"])
log = logging.getLogger("obramap.reports")


@router.post("", status_code=201, dependencies=[Depends(report_ip_limiter)])
async def create_report(
    data: ReportCreateIn, user: User = Depends(require_verified), db: AsyncSession = Depends(get_db)
):
    """Submit a report on a contractor profile, chat conversation, or job listing."""
    report_limiter.check(f"u{user.id}")
    conv_id = job_id = None

    if data.target_type == "profile":
        prof = await db.get(ContractorProfile, data.target_id)
        if not prof or not prof.user.is_active or prof.user.banned_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Perfil no encontrado")
        reported_uid = prof.user_id
    elif data.target_type == "job":
        job = await db.get(Job, data.target_id)
        if not job or not job.owner.is_active or job.owner.banned_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Obra no encontrada")
        reported_uid = job.owner_id
        job_id = job.id
    else:  # chat
        c = await db.scalar(
            select(Conversation).where(
                Conversation.id == data.target_id,
                or_(Conversation.client_id == user.id, Conversation.contractor_id == user.id),
            )
        )
        if not c:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversación no encontrada")
        reported_uid = chat.other_id(c, user.id)
        conv_id = c.id
        job_id = c.job_id

    if reported_uid == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No puedes denunciarte a ti mismo")

    rep = Report(
        reporter_id=user.id,
        reported_user_id=reported_uid,
        target_type=data.target_type,
        conversation_id=conv_id,
        job_id=job_id,
        reason=data.reason,
        comment=data.comment,
        status="open",
    )
    db.add(rep)
    await db.commit()
    log.warning(
        "Report #%s created: type=%s reporter=%s reported=%s reason=%s",
        rep.id,
        rep.target_type,
        user.id,
        reported_uid,
        rep.reason,
    )
    return {"id": rep.id, "status": rep.status}
