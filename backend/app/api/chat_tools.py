"""Messenger productivity tools: quick replies (everyone), proposal templates and auto-reply (contractors).
Everything is per user: other users' rows are invisible (404)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.deps import get_current_user, require_contractor
from app.models.contractor_profile import ContractorProfile
from app.models.conversation import OfferTemplate, SavedReply
from app.models.user import Role, User
from app.schemas.conversation import AutoReplyIO, RepliesOut, ReplyIn, ReplyOut, TemplateIn, TemplateOut

router = APIRouter(prefix="/chat", tags=["messages"])

MAX_REPLIES, MAX_TEMPLATES = 100, 30

SUGGESTIONS = {
    Role.contractor: [
        "¡Hola! Gracias por escribir. ¿Me puedes enviar unas fotos de la zona y los metros aproximados?",
        "Puedo pasar a verlo esta semana sin compromiso. ¿Qué día te va mejor?",
        "Te envío el presupuesto por aquí en cuanto lo tenga. El pago queda protegido en ObraMap.",
        "¡Obra terminada! Cuando lo revises, confirma en el chat para liberar el pago. ¡Gracias!",
    ],
    Role.client: [
        "Hola, ¿cuándo podrías pasar a ver la obra?",
        "¿El presupuesto incluye material y limpieza?",
        "Perfecto, te envío fotos ahora mismo.",
        "Gracias, lo reviso y te digo algo hoy.",
    ],
}


# ── quick replies ──
@router.get("/replies", response_model=RepliesOut)
async def list_replies(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(SavedReply).where(SavedReply.user_id == user.id).order_by(SavedReply.id))).all()
    return RepliesOut(items=[ReplyOut(id=r.id, text=r.text) for r in rows], suggestions=SUGGESTIONS[user.role])


@router.post("/replies", response_model=ReplyOut, status_code=201)
async def add_reply(data: ReplyIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if await db.scalar(select(func.count(SavedReply.id)).where(SavedReply.user_id == user.id)) >= MAX_REPLIES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Máximo {MAX_REPLIES} respuestas rápidas")
    r = SavedReply(user_id=user.id, text=data.text)
    db.add(r)
    await db.commit()
    return ReplyOut(id=r.id, text=r.text)


@router.delete("/replies/{reply_id}", status_code=204)
async def delete_reply(reply_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    r = await db.get(SavedReply, reply_id)
    if not r or r.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Respuesta no encontrada")
    await db.delete(r)
    await db.commit()


# ── proposal templates ──
def _tpl(t: OfferTemplate) -> TemplateOut:
    return TemplateOut(id=t.id, title=t.title, price_cents=t.price_cents, days=t.days, message=t.message)


@router.get("/offer-templates", response_model=list[TemplateOut])
async def list_templates(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(OfferTemplate).where(OfferTemplate.user_id == user.id).order_by(OfferTemplate.title))
    return [_tpl(t) for t in rows]


@router.post("/offer-templates", response_model=TemplateOut, status_code=201)
async def add_template(data: TemplateIn, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    if await db.scalar(select(func.count(OfferTemplate.id)).where(OfferTemplate.user_id == user.id)) >= MAX_TEMPLATES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Máximo {MAX_TEMPLATES} plantillas")
    t = OfferTemplate(user_id=user.id, **data.model_dump())
    db.add(t)
    await db.commit()
    return _tpl(t)


@router.delete("/offer-templates/{tpl_id}", status_code=204)
async def delete_template(tpl_id: int, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    t = await db.get(OfferTemplate, tpl_id)
    if not t or t.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plantilla no encontrada")
    await db.delete(t)
    await db.commit()


# ── auto-reply ──
async def _profile(db: AsyncSession, user: User) -> ContractorProfile:
    prof = await db.get(ContractorProfile, user.id)
    if not prof:
        raise HTTPException(status.HTTP_409_CONFLICT, "Crea tu perfil de profesional primero")
    return prof


@router.get("/auto-reply", response_model=AutoReplyIO)
async def get_auto_reply(user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    return AutoReplyIO(text=(await _profile(db, user)).auto_reply)


@router.put("/auto-reply", response_model=AutoReplyIO)
async def set_auto_reply(data: AutoReplyIO, user: User = Depends(require_contractor), db: AsyncSession = Depends(get_db)):
    prof = await _profile(db, user)
    prof.auto_reply = data.text
    await db.commit()
    return AutoReplyIO(text=prof.auto_reply)
